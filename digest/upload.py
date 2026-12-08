import logging
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def upload(path, up_cfg):
    ok = True
    for target in up_cfg.get("local_dirs") or []:
        try:
            Path(target).mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            log.info("複製到 %s", target)
        except OSError as exc:
            ok = False
            log.error("複製到 %s 失敗：%s", target, exc)
    remotes = up_cfg.get("rclone_remotes") or []
    if remotes and not shutil.which("rclone"):
        log.error("找不到 rclone，略過上傳 %s", remotes)
        return False
    for remote in remotes:
        result = subprocess.run(["rclone", "copy", str(path), remote],
                                capture_output=True, text=True)
        if result.returncode == 0:
            log.info("上傳到 %s", remote)
        else:
            ok = False
            log.error("上傳到 %s 失敗：%s", remote, result.stderr.strip()[-300:])
            continue
        keep = up_cfg.get("remote_keep_days")
        if keep:
            result = subprocess.run(["rclone", "delete", remote, "--include", "digest-*.epub",
                                     "--min-age", f"{keep}d"], capture_output=True, text=True)
            if result.returncode != 0:
                log.warning("清理 %s 舊檔失敗：%s", remote, result.stderr.strip()[-300:])
    return ok


def pull_state(remote, local_path):
    """從雲端取回已讀紀錄；雲端還沒有就當作第一次跑"""
    result = subprocess.run(["rclone", "copyto", f"{remote}/{local_path.name}", str(local_path)],
                            capture_output=True, text=True)
    if result.returncode == 0:
        log.info("取回已讀紀錄 %s", remote)
    else:
        log.warning("雲端沒有已讀紀錄或下載失敗，當作第一次跑")


def push_state(local_path, remote):
    result = subprocess.run(["rclone", "copyto", str(local_path), f"{remote}/{local_path.name}"],
                            capture_output=True, text=True)
    if result.returncode != 0:
        log.error("已讀紀錄上傳失敗：%s", result.stderr.strip()[-300:])
        return False
    return True


def cleanup(out_dir, keep_days):
    files = sorted(Path(out_dir).glob("digest-*.epub"))
    for old in files[:-keep_days] if keep_days > 0 else []:
        old.unlink()
        log.info("刪除舊檔 %s", old.name)
