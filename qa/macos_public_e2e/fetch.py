"""Stage only public, digest-pinned inputs for the disposable macOS job."""
from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

# Published Linux image, not a source build. The app layer has two subsequent
# assembly updates. Keep their original overlay order, excluding native Linux code.
REPOSITORY = "wqferan/easylink-server"
MANIFEST = "969e4acd71c1d0c0a04a76db5eb9d8ed59b1cf1f431c6ed1a38f69373dca3d34"
LAYERS = (
    "080b4f9aae37bb1d30a1d408a17d7705c63a06a6f7323692c41c68c390daf33e",
    "a02c6763f02080e451fd8e17e64de7bbf6c189c3d8abfe6d9af12869efd46929",
    "59310679f7aa20da1bdcfc0493ede7d787d1cb27531d059a16d41a3ad4eec6a7",
)
# The three product assemblies in the published image have PE machine
# AMD64, not AnyCPU. Host them in macOS x64 .NET even with a native ARM app.
APPLE_SILICON = platform.machine() == "arm64"
INPUTS = (
    ("client.dmg",
     "https://github.com/feranwq/easylink-releases/releases/download/v1.0.25/easylink_macos_arm64_v1.0.25.dmg"
     if APPLE_SILICON else
     "https://github.com/feranwq/easylink-releases/releases/download/v1.0.25/easylink_macos_x64_v1.0.25.dmg",
     "8f4dab867ab86c9e6c46ef404611e40c65127b8695bd9ac15de71c43c5926542"
     if APPLE_SILICON else "f8846282ebb80761b802e2a72c8676929fdb49a7bd7168657a872de0c8db164d"),
    ("dotnet.tar.gz",
     "https://builds.dotnet.microsoft.com/dotnet/aspnetcore/Runtime/10.0.16/aspnetcore-runtime-10.0.16-osx-x64.tar.gz",
     "7eef701dbcc5af6093e58375dbd369050c5e53e3e3ab4a6c8fac609d1d8bb8cf8ec9c525074dafb58fc7d0d0829bbddf40a644e96b16b73a4202b2cc80afbbba"),
    ("sqlite.zip",
     "https://api.nuget.org/v3-flatcontainer/sqlitepclraw.lib.e_sqlite3/2.1.13/sqlitepclraw.lib.e_sqlite3.2.1.13.nupkg",
     "d07d13b4779123cfa56b3348b504d57a2ab6fc10c764fb6e2c9d787987e39201"),
)


def fetch(url: str, destination: Path, digest: str, *, headers: Path | None = None) -> None:
    args = ["curl", "--disable", "--silent", "--show-error", "--fail", "--location",
            "--proto", "=https", "--proto-redir", "=https", "--max-time", "120",
            "--retry", "2", "--max-filesize", "140000000", "--output", str(destination)]
    if headers is not None:
        args.extend(["--header", "@" + str(headers)])
    subprocess.run([*args, url], check=True, timeout=380, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if digest:
        hasher = hashlib.sha512() if len(digest) == 128 else hashlib.sha256()
        with destination.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(block)
        if hasher.hexdigest() != digest:
            raise ValueError("digest")


def extract_layer(layer: Path, base: Path) -> None:
    with tarfile.open(layer, "r:*") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if (not member.isfile() or name.is_absolute() or ".." in name.parts or
                    not name.parts or name.parts[0] != "app" or name.name.startswith("._") or
                    name.suffix not in (".dll", ".json", ".xml")):
                continue
            target = base.joinpath(*name.parts[1:])
            target.parent.mkdir(exist_ok=True, parents=True)
            with archive.extractfile(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def stage(directory: Path) -> None:
    for filename, url, digest in INPUTS:
        print("Checking public input:", filename, flush=True)
        fetch(url, directory / filename, digest)

    print("Checking published service manifest and application layers", flush=True)
    root = f"https://registry-1.docker.io/v2/{REPOSITORY}/"
    token_path = directory / "registry-token.json"
    headers = directory / "headers"
    fetch(f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{REPOSITORY}:pull",
          token_path, "")
    token = json.loads(token_path.read_bytes())["token"]
    if not isinstance(token, str) or not token.isprintable():
        raise ValueError("invalid registry response")
    headers.write_text(f"Authorization: Bearer {token}\nAccept: application/vnd.oci.image.manifest.v1+json\n")
    token_path.unlink()
    manifest = directory / "manifest"
    fetch(root + "manifests/sha256:" + MANIFEST, manifest, MANIFEST, headers=headers)
    ordered = [item["digest"] for item in json.loads(manifest.read_bytes())["layers"]]
    if [key for key in ordered if key in {"sha256:" + digest for digest in LAYERS}] != ["sha256:" + d for d in LAYERS]:
        raise ValueError("manifest layers")
    app = directory / "server"
    app.mkdir()
    for digest in LAYERS:
        layer = directory / "layer.tar"
        fetch(root + "blobs/sha256:" + digest, layer, digest, headers=headers)
        extract_layer(layer, app)
        layer.unlink()
    headers.unlink()

    # Run the published managed assemblies with their matching macOS SQLite
    # dependency; this lane intentionally does not claim a Docker runtime test.
    deps = json.loads((app / "EasyLink.Server.deps.json").read_bytes())["libraries"]
    if "SQLitePCLRaw.lib.e_sqlite3/2.1.13" not in deps or not (app / "EasyLink.Server.dll").is_file():
        raise ValueError("managed dependency mismatch")
    with zipfile.ZipFile(directory / "sqlite.zip") as archive:
        (app / "libe_sqlite3.dylib").write_bytes(archive.read("runtimes/osx-x64/native/libe_sqlite3.dylib"))
    print("PASS: verified public service assembly layers, ASP.NET Core and SQLite for macOS", flush=True)


if __name__ == "__main__":
    try:
        stage(Path(sys.argv[1]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        # No redirect URLs, headers, registry tokens or raw bodies in Actions.
        print("FAIL: public dependency verification:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
