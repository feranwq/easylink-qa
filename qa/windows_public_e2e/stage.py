"""Stage pinned public binaries only; keep argument and registry data private."""
import sys
from pathlib import Path
from qa.macos_public_e2e import fetch as artifact

if __name__ == "__main__":
    root = Path(sys.argv[1])
    try:
        source = list(artifact.INPUTS)
        # Reuse the same manifest/layer verification and public SQLite nupkg.
        artifact.INPUTS = (
            ("Setup.exe", "https://github.com/feranwq/easylink-releases/releases/download/v1.0.24/easylink_win_x64_setup_v1.0.24.exe",
             "bd5fda03b40aa12a1abdb84722c81208f1493bd267f17ddda85ddb3393dbaca5"),
            next(item for item in source if item[0] == "sqlite.zip"),
        )
        artifact.stage(root)
        import zipfile
        (root / "server/libe_sqlite3.dylib").unlink()
        (root / "server/e_sqlite3.dll").write_bytes(zipfile.ZipFile(root / "sqlite.zip").read(
            "runtimes/win-x64/native/e_sqlite3.dll"))
        print("PASS: SHA-256 pinned Windows v1.0.24 setup and verified published service layers; Windows SQLite selected", flush=True)
    except Exception as error:
        print("FAIL: public Windows prerequisites:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
