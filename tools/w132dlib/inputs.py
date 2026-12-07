# SPDX-License-Identifier: MIT
"""Resolve official upstream versions and freeze every maintained input."""

import base64
import copy
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .common import (
    ROOT,
    api,
    apt_suite,
    debian_release,
    download,
    output,
    read_json,
    request,
    require,
    write_json,
)

INPUT_DIRS = (
    "userpatches/kernel/w132d",
    "userpatches/extensions/w132d",
    "userpatches/extensions/rkbin-tools",
    "userpatches/overlay",
    "userpatches/u-boot",
    "userpatches/config",
    "tools",
    "vendor/rkdeveloptool",
    "flash",
    "config",
    ".github",
    "tests",
)
ARMBIAN_API = "https://api.github.com/repos/armbian/build"


def debian_stable():
    with tempfile.TemporaryDirectory(prefix="w132d-debian-") as temporary:
        signed = Path(temporary) / "InRelease"
        with request(
            "https://deb.debian.org/debian/dists/stable/InRelease"
        ) as response:
            signed.write_bytes(response.read())
        release = output(
            [
                "gpgv",
                "--keyring",
                "/usr/share/keyrings/debian-archive-keyring.gpg",
                "--output",
                "-",
                signed,
            ]
        )
    fields = dict(re.findall(r"(?m)^([A-Za-z]+): ([^\n]+)$", release))
    require(
        fields.get("Origin") == "Debian"
        and fields.get("Suite") == "stable"
        and "arm64" in fields.get("Architectures", "").split(),
        "Debian did not report a stable arm64 release",
    )
    return debian_release({"build": {"release": fields["Codename"]}})


def armbian_for_debian(debian):
    assets = api("https://github.armbian.com/armbian-images.json")["assets"]
    versions = {
        asset["armbian_version"]
        for asset in assets
        if asset.get("distro") == debian
        and asset.get("board_support") == "conf"
        and asset.get("variant") == "minimal"
        and not asset.get("file_application")
        and urlsplit(asset.get("file_url", "")).hostname == "dl.armbian.com"
        and re.fullmatch(r"\d+\.\d+\.\d+", asset.get("armbian_version", ""))
    }
    if not versions:
        return None
    branches = {}
    for entry in api(ARMBIAN_API + "/git/matching-refs/heads/v"):
        ref = entry["ref"].removeprefix("refs/heads/")
        if re.fullmatch(r"v\d{2}\.\d{1,2}", ref):
            series = tuple(map(int, ref[1:].split(".")))
            require(series not in branches, "Ambiguous Armbian stable branch")
            branches[series] = (ref, entry["object"]["sha"])
    for version in sorted(
        versions, key=lambda value: tuple(map(int, value.split("."))), reverse=True
    ):
        series = tuple(map(int, version.split(".")[:2]))
        if series not in branches:
            continue
        branch, commit = branches[series]
        require(re.fullmatch(r"[a-f0-9]{40}", commit), "Invalid Armbian branch commit")
        try:
            support = api(
                f"{ARMBIAN_API}/contents/config/distributions/{debian}/support?ref={commit}"
            )
        except HTTPError as error:
            if error.code == 404:
                continue
            raise
        if base64.b64decode(support["content"]).strip() == b"supported":
            return {"version": version, "branch": branch, "commit": commit}
    return None


def release_version(channel, now=None, run_id=None, attempt=None):
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    run_id = str(run_id or os.environ.get("GITHUB_RUN_ID", int(now.timestamp())))
    attempt = str(attempt or os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    require(
        run_id.isdigit() and attempt.isdigit(), "Run ID and attempt must be numeric"
    )
    version = f"{now.astimezone(ZoneInfo('Asia/Shanghai')):%Y%m%d}.{run_id}.{attempt}"
    return version + ("~experimental" if channel == "experimental" else "")


def resolve_tag(repository, tag):
    data = api(f"https://api.github.com/repos/{repository}/commits/{tag}")
    require(re.fullmatch(r"[a-f0-9]{40}", data["sha"]), "Invalid upstream commit")
    return data["sha"]


def kernel_and_uboot():
    data = api("https://www.kernel.org/releases.json")
    versions = [
        r["version"]
        for r in data["releases"]
        if r["moniker"] in ("stable", "mainline")
        and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", r["version"])
    ]
    require(bool(versions), "kernel.org did not report a stable release")
    kernel = max(versions, key=lambda v: tuple(map(int, v.split("."))))
    # U-Boot publishes signed Git tags rather than GitHub Releases. Include
    # maintenance releases, but exclude RC, concept and vendor tags.
    tags = []
    for page in range(1, 101):
        batch = api(
            f"https://api.github.com/repos/u-boot/u-boot/tags?per_page=100&page={page}"
        )
        tags.extend(
            t["name"]
            for t in batch
            if re.fullmatch(r"v\d{4}\.\d{2}(?:\.\d+)?", t["name"])
        )
        if len(batch) < 100:
            break
    require(bool(tags), "No official U-Boot release found")
    uboot = max(tags, key=lambda tag: tuple(map(int, tag[1:].split("."))))
    return {
        "linux": {
            "tag": "v" + kernel,
            "commit": resolve_tag("gregkh/linux", "v" + kernel),
        },
        "uboot": {"tag": uboot, "commit": resolve_tag("u-boot/u-boot", uboot)},
    }


def source_hashes():
    """Hash the committed contents and modes of every maintained input path."""
    path_arguments = []
    for directory in INPUT_DIRS:
        path_arguments.extend(["--", directory])
    names = output(["git", "ls-files", "-z", "--"] + path_arguments, cwd=ROOT).split(
        "\0"
    )
    hashes = {}
    for name in names:
        if not name:
            continue
        path = ROOT / name
        if path.is_symlink():
            data = b"link:" + os.readlink(path).encode()
        elif path.is_file():
            data = str(path.stat().st_mode & 0o111).encode() + b":" + path.read_bytes()
        else:
            continue
        digest = hashlib.sha256()
        digest.update(name.encode() + b"\0" + data + b"\0")
        hashes[name] = digest.hexdigest()
    return hashes


def maintained_digest(lock):
    """Hash build inputs while retaining documentation and tests in the full lock."""
    build_inputs = {
        name: digest
        for name, digest in lock.get("inputs", {}).items()
        if not name.endswith(".md") and not name.startswith("tests/")
    }
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "inputs": build_inputs,
                "blobs": lock.get("blobs", {}),
                "debian": debian_release(lock),
            },
            sort_keys=True,
        ).encode()
    )
    return digest.hexdigest()


def create_lock(
    path,
    channel="experimental",
    latest=False,
    initialize=False,
    debian=None,
    follow_debian=False,
):
    pins = read_json(ROOT / "config/sources.json")
    lock = copy.deepcopy(pins)
    if debian is not None:
        lock["build"]["release"] = debian
    release = debian_release(lock)
    armbian = None
    if follow_debian:
        candidate = debian_stable()
        if candidate != release:
            armbian = armbian_for_debian(candidate)
            if armbian:
                release = candidate
    if (latest or debian is not None) and armbian is None:
        armbian = armbian_for_debian(release)
        require(
            armbian is not None,
            f"Armbian has no supported stable release for Debian {release}",
        )
    if armbian:
        lock["armbian"] = {"repository": pins["armbian"]["repository"], **armbian}
    lock["build"]["release"] = release
    if latest:
        for name, info in kernel_and_uboot().items():
            lock[name].update(info)
        version = lock["linux"]["tag"][1:]
        # Download the checksum from kernel.org over authenticated HTTPS.
        base = f"https://cdn.kernel.org/pub/linux/kernel/v{version.split('.')[0]}.x"
        with request(base + "/sha256sums.asc") as f:
            sums = f.read().decode()
        matches = re.findall(
            rf"^([0-9a-f]{{64}})\s+linux-{re.escape(version)}\.tar\.xz$",
            sums,
            re.MULTILINE,
        )
        require(len(matches) == 1, "Missing or ambiguous Linux archive checksum")
        lock["linux"].update(url=f"{base}/linux-{version}.tar.xz", sha256=matches[0])
    lock.update(
        schema=1,
        channel=channel,
        version=release_version(channel),
        primary_debian=debian_release(pins),
        preview=follow_debian,
        project_commit=output(["git", "rev-parse", "HEAD"], cwd=ROOT),
        project_dirty=bool(output(["git", "status", "--porcelain"], cwd=ROOT)),
        inputs=source_hashes(),
        created_at=datetime.now(ZoneInfo("UTC")).isoformat(),
    )
    lock["source_date_epoch"] = int(
        output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT)
    )
    require(
        not initialize or channel == "stable",
        "Initialize the repository with a complete stable release",
    )
    lock["initialize_repository"] = initialize
    write_json(path, lock)
    return lock


def validate_lock(lock):
    require(lock["schema"] == 1, "Unsupported manifest schema")
    require(lock["channel"] in ("stable", "experimental"), "Invalid channel")
    debian_release(lock)
    if "primary_debian" in lock:
        configured = debian_release(read_json(ROOT / "config/sources.json"))
        require(lock["primary_debian"] == configured, "Manifest primary Debian release disagrees with the project configuration")
    require(isinstance(lock.get("preview", False), bool), "Invalid Debian candidate mode")
    require(
        re.fullmatch(r"\d{8}\.\d+\.\d+(?:~experimental)?", lock["version"]),
        "Invalid package version",
    )
    require(
        lock["version"].endswith("~experimental")
        == (lock["channel"] == "experimental"),
        "Version and channel disagree",
    )
    require(
        lock["inputs"] == source_hashes(), "Maintained inputs changed after locking"
    )
    require(
        lock["project_commit"] == output(["git", "rev-parse", "HEAD"], cwd=ROOT),
        "Project commit changed after locking",
    )
    if not lock["project_dirty"]:
        require(
            not output(["git", "status", "--porcelain"], cwd=ROOT),
            "Release checkout changed after locking",
        )
    for name in ("linux", "armbian", "uboot"):
        require(
            re.fullmatch(r"[0-9a-f]{40}", lock[name]["commit"]),
            f"Unpinned {name} source",
        )
    require(
        re.fullmatch(r"v\d+\.\d+(?:\.\d+)?", lock["linux"]["tag"]),
        "RC kernels are not allowed",
    )
    armbian = lock["armbian"]
    if "branch" in armbian:
        version = armbian["version"]
        branch = armbian["branch"]
        require(
            re.fullmatch(r"\d+\.\d+\.\d+", version)
            and re.fullmatch(r"v\d{2}\.\d{1,2}", branch)
            and list(map(int, version.split(".")[:2]))
            == list(map(int, branch[1:].split("."))),
            "Armbian branch must match its official release series",
        )
    else:
        require(
            re.fullmatch(r"v\d+\.\d+\.\d+", armbian["tag"]),
            "Only official Armbian releases are allowed",
        )
    require(
        re.fullmatch(r"v\d{4}\.\d{2}(?:\.\d+)?", lock["uboot"]["tag"]),
        "Only official U-Boot releases are allowed",
    )


def changed(lock, state=None):
    from .repository import remote_state

    suite = apt_suite(debian_release(lock), "stable")
    if state is None:
        state = remote_state(
            lock["repository"], lock.get("initialize_repository", False)
        )
    history = state.get("channels", {}).get(suite, [])
    if not history:
        return True
    if any(
        lock[name] != history[0].get(name) for name in ("linux", "armbian", "uboot")
    ):
        return True
    return maintained_digest(lock) != history[0].get("inputs_digest")


def fetch(lock):
    validate_lock(lock)
    root = ROOT / "cache/inputs"
    files = {}
    for name, spec in {"linux": lock["linux"], **lock["blobs"]}.items():
        files[name] = str(
            download(
                spec["url"],
                root / spec["sha256"] / Path(spec["url"]).name,
                spec["sha256"],
            )
        )
    return files
