"""Verify Debian packages and publish the complete versioned release."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = "sen0658-pc"
COMPANION = f"{PACKAGE}-src"
SUITES = {"bookworm": "deb12u1", "trixie": "deb13u1"}
ARCHES = ("amd64", "arm64", "armhf")
MANIFEST = "debian-packages.json"
CHECKSUMS = "SHA256SUMS"
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,179}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=180).stdout.strip()


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def validate_asset(path):
    valid_name = SAFE_NAME.fullmatch(path.name) and ".." not in path.name
    require(valid_name and path.is_file() and not path.is_symlink() and path.stat().st_size > 0,
            f"Invalid asset {path}")


def release_context():
    repo = os.environ["GITHUB_REPOSITORY"].lower()
    marker = json.loads(Path("embarcos-pkg.json").read_text())
    tag = marker["release_tag"]
    require(marker["schema_version"] == 1 and marker["url"] == f"https://github.com/{repo}",
            "Invalid packaging marker for this repository")
    require(re.fullmatch(r"v[0-9]+(?:\.[0-9]+)+", tag), "Invalid release tag")
    require(run("dpkg-parsechangelog", "-S", "Version") == tag[1:], "Changelog and marker version differ")
    commit = run("git", "rev-parse", "HEAD")
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/"):
        require(ref == f"refs/tags/{tag}" and run("git", "rev-parse", f"{ref}^{{commit}}") == commit,
                "Tag must resolve to the source checkout selected by the packaging marker")
    epoch = int(run("git", "show", "-s", "--format=%ct", commit))
    stamp = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y%m%d%H%M")
    versions = {suite: f"{tag[1:]}+{revision}+{stamp}" for suite, revision in SUITES.items()}
    manifest = {"schema": 1, "repository": marker["url"], "tag": tag, "source_commit": commit}
    return manifest, versions


def package_record(path, suite):
    fields = "${Package}\n${Version}\n${Architecture}"
    package, version, arch = run("dpkg-deb", "-W", f"--showformat={fields}", str(path)).splitlines()
    require(path.name == f"{package}_{version}_{arch}.deb", f"Noncanonical package filename {path.name}")
    return {"asset": path.name, "suite": suite, "package": package, "version": version,
            "architecture": arch, "size": path.stat().st_size, "sha256": digest(path)}


def checksums(directory):
    return "".join(f"{digest(path)}  {path.name}\n" for path in sorted(directory.iterdir()) if path.name != CHECKSUMS)


def stage(builds, directory, extras):
    manifest, versions = release_context()
    directory.mkdir(parents=True)
    expected_targets = {f"packages-{suite}-{arch}" for suite in SUITES for arch in ARCHES}
    require({path.name for path in builds.iterdir()} == expected_targets, "Missing or unexpected target artifacts")
    records = []
    for suite, version in versions.items():
        for arch in ARCHES:
            target = builds / f"packages-{suite}-{arch}"
            runtime = f"{PACKAGE}_{version}_{arch}"
            expected = {f"{runtime}.deb", f"{runtime}.changes", f"{runtime}.buildinfo"}
            if arch == "amd64":
                expected.update({f"{COMPANION}_{version}_all.deb", f"{PACKAGE}_{version}.dsc", f"{PACKAGE}_{version}.tar.xz"})
            require({path.name for path in target.iterdir()} == expected, f"Unexpected artifacts in {target.name}")
            for path in sorted(target.iterdir()):
                validate_asset(path)
                if path.suffix == ".deb":
                    records.append(package_record(path, suite))
                shutil.copyfile(path, directory / path.name)
    if extras is not None:
        for path in extras.iterdir():
            validate_asset(path)
            require(path.name.endswith((".tar.gz", ".zip", ".ipk")), f"Unexpected supplemental asset: {path.name}")
            require(not (directory / path.name).exists(), f"Duplicate asset: {path.name}")
            shutil.copyfile(path, directory / path.name)
    manifest["packages"] = records
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
    (directory / CHECKSUMS).write_text(checksums(directory))


def release_assets(repo, release_id):
    lines = run("gh", "api", "--paginate", f"repos/{repo}/releases/{release_id}/assets?per_page=100", "--jq", ".[]")
    assets = [json.loads(line) for line in lines.splitlines()]
    return {asset["name"]: asset for asset in assets}


def same_asset(repo, asset, path):
    if asset["state"] != "uploaded" or asset["size"] != path.stat().st_size:
        return False
    expected = digest(path)
    if asset.get("digest"):
        return asset["digest"] == f"sha256:{expected}"
    with tempfile.TemporaryFile() as downloaded:
        subprocess.run(("gh", "api", "-H", "Accept: application/octet-stream",
                        f"repos/{repo}/releases/assets/{asset['id']}"), stdout=downloaded, check=True, timeout=180)
        downloaded.seek(0)
        return hashlib.file_digest(downloaded, "sha256").hexdigest() == expected


def publish(directory):
    context, versions = release_context()
    manifest = json.loads((directory / MANIFEST).read_text())
    rows = manifest.pop("packages")
    require(manifest == context, "Staged manifest does not describe this checkout")
    files = {path.name: path for path in directory.iterdir()}
    for path in files.values():
        validate_asset(path)
    expected = {(suite, PACKAGE, arch) for suite in SUITES for arch in ARCHES}
    expected.update((suite, COMPANION, "all") for suite in SUITES)
    actual = {(row["suite"], row["package"], row["architecture"]) for row in rows}
    require(len(rows) == len(expected) and actual == expected, "Incomplete Debian package matrix")
    require({row["asset"] for row in rows} == {name for name in files if name.endswith(".deb")},
            "Manifest and staged packages differ")
    for row in rows:
        require(row["version"] == versions[row["suite"]] and row == package_record(files[row["asset"]], row["suite"]),
                f"Package differs from its manifest entry: {row['asset']}")
    require(files[CHECKSUMS].read_text() == checksums(directory), "Staged checksum file differs")

    tag = context["tag"]
    commit = context["source_commit"]
    repo = context["repository"].removeprefix("https://github.com/")
    require(os.environ.get("GITHUB_REF") == f"refs/tags/{tag}", "Release publication requires the marked tag")
    require(run("gh", "api", f"repos/{repo}/commits/{tag}", "--jq", ".sha") == commit, "Remote tag changed")
    marker = f"<!-- debian-release-source: {commit} -->"
    lines = run("gh", "api", "--paginate", f"repos/{repo}/releases?per_page=100", "--jq",
                f".[] | select(.tag_name == {json.dumps(tag)})")
    if lines:
        entry = json.loads(lines)
    else:
        notes = f"Debian Bookworm and Trixie packages, plus Linux, Windows and OpenWrt builds.\n\n{marker}"
        entry = json.loads(run("gh", "api", "--method", "POST", f"repos/{repo}/releases",
                               "--raw-field", f"tag_name={tag}", "--raw-field", f"name={tag}",
                               "--raw-field", f"target_commitish={commit}", "--raw-field", f"body={notes}",
                               "--field", "draft=true", "--field", "prerelease=false"))
    require(entry["tag_name"] == tag and not entry["prerelease"], "Unexpected release identity")
    current = release_assets(repo, entry["id"])
    require(current.keys() <= files.keys(), "Release contains unexpected assets")

    order = sorted(files, key=lambda name: (name in {MANIFEST, CHECKSUMS}, name))
    for name in order:
        path, asset = files[name], current.get(name)
        if asset and same_asset(repo, asset, path):
            continue
        require(entry["draft"] and marker in (entry.get("body") or ""), f"Cannot change release asset {name}")
        if asset:
            run("gh", "api", "--method", "DELETE", f"repos/{repo}/releases/assets/{asset['id']}")
        try:
            run("gh", "release", "upload", tag, str(path), "--repo", repo)
        except subprocess.CalledProcessError:
            # An upload can reach GitHub even if the CLI loses the response.
            current = release_assets(repo, entry["id"])
            if name not in current:
                raise
        else:
            current = release_assets(repo, entry["id"])
        require(name in current and same_asset(repo, current[name], path), f"Upload verification failed for {name}")

    require(current.keys() == files.keys(), "Published asset list would differ from staging")
    if entry["draft"]:
        run("gh", "release", "edit", tag, "--repo", repo, "--draft=false")
    print(f"Verified {len(rows)} Debian packages for {repo} {tag}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage")
    staging.add_argument("builds", type=Path)
    staging.add_argument("directory", type=Path)
    staging.add_argument("--extras", type=Path)
    publishing = commands.add_parser("publish")
    publishing.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "stage":
            stage(args.builds, args.directory, args.extras)
        else:
            publish(args.directory)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"{error}: {error.stderr}\n")
    except (ValueError, KeyError, OSError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Debian release: {error}\n")


if __name__ == "__main__":
    main()
