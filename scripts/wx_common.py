"""Shared helpers for wx-cli discovery and self-message identification (stdlib only)."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def find_wx(explicit=None):
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("WX_CLI_PATH"):
        candidates.append(os.environ["WX_CLI_PATH"])
    w = shutil.which("wx") or shutil.which("wx.exe")
    if w:
        candidates.append(w)
    home = Path.home()
    candidates.append(str(home / ".workbuddy" / "binaries" / "wx-cli" / ("wx.exe" if os.name == "nt" else "wx")))
    candidates.append(str(home / ".local" / "bin" / "wx"))
    for c in candidates:
        if c and Path(c).is_file():
            return str(Path(c).resolve())
    return None


def run_wx(wx_path, args, timeout=120):
    return subprocess.run(
        [wx_path] + list(args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def run_wx_json(wx_path, args, timeout=180):
    p = run_wx(wx_path, args, timeout=timeout)
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeError(f"wx {' '.join(args[:2])} failed (code={p.returncode}): {(p.stderr or p.stdout)[:200]}")
    return json.loads(p.stdout)


def self_wxid_from_doctor(doctor_json):
    for c in doctor_json.get("checks", []):
        if c.get("name") == "config.json" and c.get("detail"):
            # detail looks like D:\xwechat_files\wxid_xxx_4c66\db_storage
            parts = re.split(r"[\\/]+", c["detail"])
            for part in reversed(parts):
                m = re.match(r"^(wxid_[0-9a-zA-Z]+)(?:_[0-9a-fA-F]{4})?$", part)
                if m:
                    return m.group(1)
    return None


def get_self_identity(wx_path, extra_names=None):
    doc = run_wx_json(wx_path, ["doctor", "--json"], timeout=60)
    self_wxid = self_wxid_from_doctor(doc)
    self_names = set(extra_names or [])
    if self_wxid:
        try:
            contacts = run_wx_json(wx_path, ["contacts", "-q", self_wxid, "--json"], timeout=60)
            items = contacts if isinstance(contacts, list) else contacts.get("contacts", [])
            for it in items:
                if it.get("username") == self_wxid and it.get("display"):
                    self_names.add(it["display"])
        except Exception:
            pass
    return {
        "self_wxid": self_wxid,
        "self_names": sorted(self_names),
        "doctor_ok": bool(doc.get("checks")) and all(c.get("ok") for c in doc["checks"]),
        "checks": [{"name": c.get("name"), "ok": c.get("ok"), "detail": c.get("detail"), "fix": c.get("fix")} for c in doc.get("checks", [])],
    }


def is_me_message(m, chat_type, self_wxid, self_names):
    if m.get("type") == "系统":
        return False
    sender = m.get("sender") or ""
    su = m.get("sender_username") or ""
    if chat_type == "private":
        # In wx-cli private history, counterpart messages carry sender="" and self messages carry non-empty sender.
        return bool(sender)
    # group / other chats: prefer stable wxid, fall back to known self display names
    if su:
        return bool(self_wxid) and su == self_wxid
    return bool(sender) and sender in self_names
