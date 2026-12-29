"""Locate, verify, and optionally install wx-cli for Windows/macOS (stdlib only)."""
import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wx_common import find_wx, get_self_identity, run_wx  # noqa: E402

REPO = "jackwener/wx-cli-again"
PIN_VERSION = "v0.6.4"
PIN_SHA256 = "f514d3650b2f267ab2f3f71487593eb09151fdb7f010add70de058a7b8780c2a"
PIN_SIZE = 11842560


def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "wechat-annual-report-skill"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download_file(urls, dest_tmp, expected_size, expected_sha256, chunk_timeout=90):
    last_err = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "wechat-annual-report-skill"})
            h = hashlib.sha256()
            total = 0
            with urllib.request.urlopen(req, timeout=chunk_timeout) as r, open(dest_tmp, "wb") as f:
                while True:
                    buf = r.read(1024 * 256)
                    if not buf:
                        break
                    f.write(buf)
                    h.update(buf)
                    total += len(buf)
            if expected_size and total != expected_size:
                raise RuntimeError(f"size mismatch: got {total}, expected {expected_size}")
            if expected_sha256 and h.hexdigest().lower() != expected_sha256.lower():
                raise RuntimeError(f"sha256 mismatch: got {h.hexdigest()}")
            return url
        except Exception as e:
            last_err = e
            if dest_tmp.exists():
                dest_tmp.unlink()
    raise RuntimeError(f"all download sources failed: {last_err}")


def install_wx_windows():
    dest_dir = Path.home() / ".workbuddy" / "binaries" / "wx-cli"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "wx.exe"

    asset_url = f"https://github.com/{REPO}/releases/download/{PIN_VERSION}/wx-windows-x86_64.exe"
    size, sha = PIN_SIZE, PIN_SHA256
    try:
        rel = http_json(f"https://api.github.com/repos/{REPO}/releases/latest")
        for a in rel.get("assets", []):
            if a.get("name") == "wx-windows-x86_64.exe":
                asset_url = a["browser_download_url"]
                size = a.get("size")
                digest = a.get("digest") or ""
                if digest.startswith("sha256:"):
                    sha = digest.split(":", 1)[1]
                break
    except Exception:
        pass  # fall back to pinned v0.6.4 with known official SHA256

    mirrors = [
        asset_url,
        "https://ghproxy.net/" + asset_url,
        "https://ghfast.top/" + asset_url,
    ]
    tmp = dest_dir / "wx.exe.downloading"
    used = download_file(mirrors, tmp, size, sha)
    os.replace(tmp, dest)
    init_p = run_wx(str(dest), ["init"], timeout=300)
    return str(dest), used, init_p.returncode, (init_p.stdout or "")[-400:] + (init_p.stderr or "")[-400:]


def main():
    ap = argparse.ArgumentParser(description="Check or install wx-cli for wechat-annual-report")
    ap.add_argument("--wx", help="Explicit path to wx binary")
    ap.add_argument("--install", action="store_true", help="Download wx-cli if missing (Windows) and run wx init")
    ap.add_argument("--self-name", action="append", default=[], help="Extra known self display name")
    args = ap.parse_args()

    wx_path = find_wx(args.wx)
    result = {"found": bool(wx_path), "wx_path": wx_path, "installed_now": False, "doctor_ok": False}
    if not wx_path and args.install:
        if os.name != "nt":
            result["error"] = (
                "macOS/Linux 请安装 wx-cli 后重试：参考 https://github.com/jackwener/wx-cli-again "
                "（macOS 需 GUI Terminal 下 sudo wx init，完整 SIP 开启时可能需要 csrutil enable --without debug）。"
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            sys.exit(2)
        path, used_url, rc, log_tail = install_wx_windows()
        result.update({"wx_path": path, "found": True, "installed_now": True, "download_url": used_url, "init_rc": rc, "init_log_tail": log_tail})

    if result.get("wx_path"):
        try:
            ident = get_self_identity(result["wx_path"], extra_names=args.self_name)
            result.update(ident)
        except Exception as e:
            result["error"] = str(e)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if (result.get("found") and result.get("doctor_ok")) else 1)


if __name__ == "__main__":
    main()
