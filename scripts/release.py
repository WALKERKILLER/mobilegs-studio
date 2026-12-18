"""Prepare and promote MobileGS releases using an authenticated maintainer's gh CLI."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64")
# Paths shipped by the Android, static console and service builds.
PRODUCT = (
    "mobile",
    "admin",
    "server",
    "shared",
    "worker",
    "requirements.txt",
    "scripts/bootstrap-worker.sh",
    "docs/development.md",
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def version(candidate):
    part = r"(0|[1-9][0-9]?)"
    match = re.fullmatch(rf"v{part}\.{part}\.{part}-rc\.([1-9][0-9]?)", candidate)
    require(match, "Expected vMAJOR.MINOR.PATCH-rc.N with components 0–99 and RC 1–99")
    major, minor, patch, rc = map(int, match.groups())
    return f"{major}.{minor}.{patch}", ((major * 100 + minor) * 100 + patch) * 100 + rc


def apk_names(tag):
    name = tag.removeprefix("v").split("-rc.")[0]
    return {abi: f"MobileGS-Studio-{name}-{abi}.apk" for abi in (*ABIS, "universal")}


def asset_names(tag):
    return (*apk_names(tag).values(), "console.tar.gz", "services.tar.gz", "SHA256SUMS")


def build_apks(directory, candidate):
    name, code = version(candidate)
    mobile = ROOT / "mobile"
    output = mobile / "build/app/outputs/flutter-apk"
    names = apk_names(candidate)
    directory.mkdir(parents=True, exist_ok=True)
    command = [
        "flutter",
        "build",
        "apk",
        "--release",
        "--no-pub",
        f"--build-name={name}",
        f"--build-number={code}",
    ]
    subprocess.run(command, cwd=mobile, check=True)
    shutil.copyfile(output / "app-release.apk", directory / names["universal"])
    # Direct downloads share a versionCode so switching between universal and ABI APKs can upgrade in place.
    env = {**os.environ, "ORG_GRADLE_PROJECT_force-version-code-ignoring-abi": "true"}
    subprocess.run([*command, "--split-per-abi"], cwd=mobile, env=env, check=True)
    for abi in ABIS:
        shutil.copyfile(output / f"app-{abi}-release.apk", directory / names[abi])


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def digest(file):
    with file.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def verify(directory, candidate):
    name, code = version(candidate)
    expected = {f"{digest(directory / f)}  {f}" for f in asset_names(candidate)[:-1]}
    lines = (directory / "SHA256SUMS").read_text().splitlines()
    require(
        len(lines) == len(expected) and set(lines) == expected,
        "Invalid checksums or unexpected release files",
    )
    require(
        {p.name for p in directory.glob("*.apk")} == set(apk_names(candidate).values()),
        "Unexpected APK set",
    )
    sdk = Path(os.environ["ANDROID_HOME"]) / "build-tools/36.0.0"
    pin = (ROOT / "mobile/android/release-cert.sha256").read_text().strip()
    for abi, filename in apk_names(candidate).items():
        verify_apk(directory / filename, abi, name, code, sdk, pin)


def check_abi(apk, abi):
    expected = set(ABIS) if abi == "universal" else {abi}
    with ZipFile(apk) as archive:
        paths = set(archive.namelist())
    present = {
        path.split("/")[1]
        for path in paths
        if path.startswith("lib/") and path.endswith(".so")
    }
    require(
        present == expected,
        f"{apk.name}: expected {sorted(expected)}, found {sorted(present)}",
    )
    for arch in expected:
        require(
            all(f"lib/{arch}/{lib}" in paths for lib in ("libapp.so", "libflutter.so")),
            f"{apk.name}: missing Flutter native payload for {arch}",
        )


def verify_apk(apk, abi, name, code, sdk, pin):
    check_abi(apk, abi)
    package = run(sdk / "aapt2", "dump", "badging", apk).splitlines()
    header = f"package: name='dev.mobilegs.mobilegs' versionCode='{code}' versionName='{name}'"
    require(
        package[0].startswith(header) and "application-debuggable" not in package,
        "Unexpected package, version or debuggable flag",
    )
    certs = run(
        sdk / "apksigner", "verify", "--verbose", "--print-certs", apk
    ).splitlines()
    require(
        "Number of signers: 1" in certs
        and f"Signer #1 certificate SHA-256 digest: {pin}" in certs,
        "Unexpected APK signer",
    )


def release(tag):
    proc = subprocess.run(
        [
            "gh",
            "release",
            "view",
            tag,
            "--json",
            "targetCommitish,isDraft,isPrerelease,assets",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode and proc.stderr.strip() == "release not found":
        return None
    require(proc.returncode == 0, proc.stderr.strip() or "Cannot query release")
    return json.loads(proc.stdout)


def check_tag(tag, sha, published=False):
    require(
        re.fullmatch("[0-9a-f]{40}", sha), "Release target must be a full commit SHA"
    )
    ref = "refs/tags/" + tag
    refs = dict(
        line.split()[::-1]
        for line in run("git", "ls-remote", "origin", ref, ref + "^{}").splitlines()
    )
    target = refs.get(ref + "^{}", refs.get(ref))
    require(
        target == sha or (not published and target is None),
        f"{tag} does not point at {sha}",
    )


def remote_files(record):
    require(
        all(a["state"] == "uploaded" for a in record["assets"]),
        "Incomplete asset upload",
    )
    return {a["name"]: a["digest"] for a in record["assets"]}


def stage(tag, sha, directory, prerelease, notes):
    check_tag(tag, sha)
    record = release(tag)
    if record is None:
        args = [
            "gh",
            "release",
            "create",
            tag,
            "--target",
            sha,
            "--draft",
            "--title",
            "MobileGS Studio " + tag[1:],
            "--notes",
            notes,
        ]
        if prerelease:
            args.extend(["--prerelease", "--latest=false"])
        run(*args)
        record = release(tag)
    require(
        record["targetCommitish"] == sha and record["isPrerelease"] == prerelease,
        "Conflicting release target or channel",
    )
    expected = {f: "sha256:" + digest(directory / f) for f in asset_names(tag)}
    existing = remote_files(record)
    require(
        existing.items() <= expected.items(), "Existing release has conflicting assets"
    )
    missing = [directory / f for f in asset_names(tag) if f not in existing]
    if missing:
        require(record["isDraft"], "Published assets cannot be replaced")
        run("gh", "release", "upload", tag, *missing)
    require(remote_files(release(tag)) == expected, "Remote asset digest mismatch")


def publish(tag, sha, prerelease, directory):
    record = release(tag)
    require(
        record
        and record["targetCommitish"] == sha
        and record["isPrerelease"] == prerelease,
        "Conflicting release metadata",
    )
    expected = {f: "sha256:" + digest(directory / f) for f in asset_names(tag)}
    require(remote_files(record) == expected, "Assets changed before publication")
    check_tag(tag, sha, published=not record["isDraft"])
    if record["isDraft"]:
        args = ["gh", "release", "edit", tag, "--draft=false"]
        if prerelease:
            args.append("--latest=false")
        run(*args)
    check_tag(tag, sha, published=True)
    final = release(tag)
    require(
        not final["isDraft"] and remote_files(final) == expected,
        "Published assets differ from the candidate",
    )


def checked_candidate(tag, directory, stable):
    record = release(tag)
    require(
        record and record["isPrerelease"] and (not stable or not record["isDraft"]),
        "A published RC is required for stable promotion"
        if stable
        else "Candidate draft missing",
    )
    sha = record["targetCommitish"]
    check_tag(tag, sha, published=not record["isDraft"])
    require(
        set(remote_files(record)) == set(asset_names(tag)),
        "Candidate asset set is incomplete",
    )
    run("gh", "release", "download", tag, "--dir", directory)
    verify(directory, tag)
    require(
        remote_files(record)
        == {f: "sha256:" + digest(directory / f) for f in asset_names(tag)},
        "Downloaded assets differ from GitHub digests",
    )
    return sha


def branch_head(branch):
    return run(
        "gh", "api", "repos/{owner}/{repo}/branches/" + branch, "--jq", ".commit.sha"
    )


def checked_gates(sha, names):
    response = json.loads(
        run(
            "gh",
            "api",
            f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100",
        )
    )
    for name in names:
        matches = [
            item
            for item in response["check_runs"]
            if item["name"] == name and item["app"]["slug"] == "github-actions"
        ]
        require(
            matches
            and max(matches, key=lambda item: item["id"])["conclusion"] == "success",
            f"{name} must pass on {sha}",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "version",
            "build-apks",
            "verify",
            "draft",
            "prerelease",
            "check-stable",
            "stable",
        ],
    )
    parser.add_argument("candidate")
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    name, code = version(args.candidate)
    if args.action == "version":
        print(name, code)
        return
    if args.action == "build-apks":
        require(args.assets is not None, "--assets is required")
        build_apks(args.assets, args.candidate)
        return
    if args.action in ("verify", "draft"):
        require(args.assets is not None, "--assets is required")
        verify(args.assets, args.candidate)
        if args.action == "draft":
            sha = (args.assets / "SOURCE_COMMIT").read_text().strip()
            require(
                sha == run("git", "rev-parse", "HEAD") == branch_head("dev"),
                "Build must match dev HEAD",
            )
            checked_gates(sha, ["integration-gate"])
            stage(
                args.candidate,
                sha,
                args.assets,
                True,
                f"Android {name} ({code}). Modern ARM phones: `{apk_names(args.candidate)['arm64-v8a']}`. "
                f"Choose `armeabi-v7a` for 32-bit ARM, `x86_64` for Intel/AMD or `universal` if unsure. "
                f"Install one APK. Source: {sha}.",
            )
        return
    stable = args.action in ("stable", "check-stable")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        sha = checked_candidate(args.candidate, directory, stable)
        head = branch_head("main" if stable else "dev")
        run("git", "merge-base", "--is-ancestor", sha, head)
        if not stable:
            checked_gates(sha, ["integration-gate"])
            publish(args.candidate, sha, True, directory)
            return
        require(
            run("git", "rev-parse", "HEAD") == head, "Check out the current main commit"
        )
        run("git", "diff", "--quiet", sha, head, "--", *PRODUCT)
        checked_gates(head, ["integration-gate", "delivery-gate"])
        if args.action == "stable":
            tag = "v" + name
            stage(
                tag,
                head,
                directory,
                False,
                f"Promoted from {args.candidate}. The APKs, console and services are identical to the tested candidate.",
            )
            publish(tag, head, False, directory)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error
