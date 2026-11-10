#!/usr/bin/env python3
"""把 Dropbox 共享文件夹整体下载为 zip，解压到 dropbox_dataset/，并清点文件格式。

用法:
    python fetch_folder.py

输出（都在当前目录下）:
    folder_data.zip           Dropbox 打包下载的原始压缩包
    dropbox_dataset/          解压后的文件夹（保留原有子目录结构）
    dropbox_manifest.csv      文件清单：相对路径、所在子目录、扩展名、大小
"""

import importlib
import subprocess
import sys

# ---------------------------------------------------------------------------
# 0. 自动安装依赖
# ---------------------------------------------------------------------------
REQUIRED = {"requests": "requests", "pandas": "pandas"}


def ensure_packages(packages):
    for module, pip_name in packages.items():
        try:
            importlib.import_module(module)
        except ImportError:
            print(f"[依赖] 未检测到 {module}，正在安装 {pip_name} ...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", pip_name])


ensure_packages(REQUIRED)

import shutil  # noqa: E402
import time  # noqa: E402
import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pandas as pd  # noqa: E402
import requests  # noqa: E402

URL = (
    "https://www.dropbox.com/scl/fo/rge18vosbmr7cvikidpom/ABC4aqGQcnNT69MqI6-rFZo"
    "?rlkey=gtqkvix04ytnvr8yl12rowkp8&st=9izq8p57&dl=1"
)
ZIP_NAME = "folder_data.zip"
OUT_DIR = "dropbox_dataset"
MANIFEST = "dropbox_manifest.csv"
JUNK = {".DS_Store", "Thumbs.db", "desktop.ini"}


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:,.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------------------
# 1. 下载（Dropbox 对文件夹链接 dl=1 会返回整个文件夹的 zip）
# ---------------------------------------------------------------------------
def download(url: str, dest: Path, retries: int = 5) -> Path:
    """流式下载；连接中断时自动重试。服务器支持 Range 时断点续传，否则从头重下。"""
    if dest.exists() and zipfile.is_zipfile(dest):
        print(f"[下载] 已存在有效的压缩包，跳过下载: {dest} ({human(dest.stat().st_size)})")
        return dest
    print(f"[下载] {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with requests.get(url, stream=True, timeout=120, headers=headers) as r:
                r.raise_for_status()
                if have and r.status_code != 206:
                    print("  服务器不支持断点续传，从头重新下载")
                    have = 0
                total = have + int(r.headers.get("Content-Length", 0))
                done, next_report = have, have
                with open(tmp, "ab" if have else "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if done >= next_report:
                            pct = f" / {human(total)} ({done / total:.0%})" if total > have else ""
                            print(f"  已下载 {human(done)}{pct}", flush=True)
                            next_report += 500 << 20
            if total > have and done != total:
                raise IOError(f"下载不完整: {done} / {total} 字节")
            break
        except (requests.exceptions.RequestException, IOError) as e:
            if attempt == retries:
                raise
            wait = 2 ** attempt
            print(f"  [重试 {attempt}/{retries - 1}] 下载中断: {type(e).__name__}，{wait} 秒后重试", flush=True)
            time.sleep(wait)
    tmp.replace(dest)
    print(f"[下载] 完成: {dest} ({human(dest.stat().st_size)})")
    if not zipfile.is_zipfile(dest):
        raise RuntimeError("下载的文件不是有效的 zip 压缩包（链接可能失效，或文件夹过大 Dropbox 拒绝打包）。")
    return dest


# ---------------------------------------------------------------------------
# 2. 解压到 dropbox_dataset/
# ---------------------------------------------------------------------------
def extract(zip_path: Path, out_dir: Path) -> None:
    out_dir.mkdir(exist_ok=True)
    root = out_dir.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        need = sum(i.file_size for i in infos)
        free = shutil.disk_usage(root).free
        print(f"[解压] 压缩包内 {len(infos):,} 个条目，解压后共 {human(need)}；磁盘剩余 {human(free)}")
        for i in infos:  # 防止 zip 路径穿越 (zip slip)
            # Dropbox 打包时会带一个名为 "/" 的根目录条目；zipfile 解压时本身会去掉开头的 "/"，这里同样处理
            name = i.filename.lstrip("/")
            if name and not (root / name).resolve().is_relative_to(root):
                raise RuntimeError(f"压缩包中存在不安全的路径: {i.filename}")
        if need > free * 0.95:
            raise RuntimeError("磁盘空间不足以完整解压，请清理空间或换到更大的磁盘。")
        zf.extractall(root)
    print(f"[解压] 完成: {root}")


# ---------------------------------------------------------------------------
# 3. 遍历并清点文件格式
# ---------------------------------------------------------------------------
def ext_of(p: Path) -> str:
    # 识别 .dta.zip、.csv.gz 这类双重扩展名
    suffixes = [s.lower() for s in p.suffixes[-2:]]
    if len(suffixes) == 2 and suffixes[1] in {".zip", ".gz", ".bz2", ".xz", ".7z"} and len(suffixes[0]) <= 6:
        return "".join(suffixes)
    return p.suffix.lower() or "(无扩展名)"


def inventory(out_dir: Path) -> pd.DataFrame:
    rows = []
    for p in sorted(out_dir.rglob("*")):
        if not p.is_file() or p.name in JUNK or "__MACOSX" in p.parts:
            continue
        rel = p.relative_to(out_dir)
        rows.append({
            "path": rel.as_posix(),
            "folder": rel.parent.as_posix() if rel.parent != Path(".") else "(根目录)",
            "name": p.name,
            "ext": ext_of(p),
            "size_bytes": p.stat().st_size,
        })
    return pd.DataFrame(rows)


def zip_inventory(zip_path: Path) -> pd.DataFrame:
    """不解压，直接从 zip 目录读取同样的清单（空间不足时使用）。"""
    rows = []
    with zipfile.ZipFile(zip_path) as zf:
        for i in zf.infolist():
            rel = Path(i.filename.lstrip("/"))
            if i.is_dir() or not i.filename.strip("/") or rel.name in JUNK or "__MACOSX" in rel.parts:
                continue
            rows.append({
                "path": rel.as_posix(),
                "folder": rel.parent.as_posix() if rel.parent != Path(".") else "(根目录)",
                "name": rel.name,
                "ext": ext_of(rel),
                "size_bytes": i.file_size,
            })
    return pd.DataFrame(rows).sort_values("path", ignore_index=True)


def nested_zip_inventory(out_dir: Path, df: pd.DataFrame) -> pd.DataFrame:
    """列出解压后目录中嵌套 zip 的内容（不解压，避免占用大量磁盘）。"""
    rows = []
    for rel in df.loc[df["ext"] == ".zip", "path"]:
        with zipfile.ZipFile(out_dir / rel) as zf:
            for i in zf.infolist():
                if i.is_dir() or "__MACOSX" in i.filename:
                    continue
                rows.append({"zip": rel, "member": i.filename, "ext": ext_of(Path(i.filename)),
                             "compressed": i.compress_size, "size_bytes": i.file_size})
    return pd.DataFrame(rows)


def report_nested(nz: pd.DataFrame) -> None:
    if nz.empty:
        return
    print("\n--- 嵌套 zip 内容（未解压）---")
    for z, g in nz.groupby("zip"):
        counts = ", ".join(f"{e} ×{n}" for e, n in g["ext"].value_counts().items())
        print(f"  {z}: {len(g)} 个文件, 解压后 {human(g['size_bytes'].sum())}  [{counts}]")
        for _, r in g.iterrows():
            print(f"    {human(r['size_bytes']):>12}  {r['member']}")


def report(df: pd.DataFrame) -> None:
    pd.set_option("display.width", 200)
    pd.set_option("display.max_rows", 1000)
    pd.set_option("display.max_colwidth", 120)

    print("\n" + "=" * 80)
    print(f"共 {len(df):,} 个文件，{df['folder'].nunique()} 个目录，总大小 {human(df['size_bytes'].sum())}")

    print("\n--- 按文件格式统计 ---")
    by_ext = (df.groupby("ext")
                .agg(文件数=("path", "size"), 总大小=("size_bytes", "sum"))
                .sort_values("文件数", ascending=False))
    by_ext["总大小"] = by_ext["总大小"].map(human)
    print(by_ext.to_string())

    print("\n--- 按目录统计（各目录内的格式分布）---")
    for folder, g in df.groupby("folder", sort=True):
        counts = ", ".join(f"{e} ×{n}" for e, n in g["ext"].value_counts().items())
        print(f"  {folder}/  [{len(g)} 个, {human(g['size_bytes'].sum())}]  {counts}")

    print("\n--- 文件列表 ---")
    for _, r in df.iterrows():
        print(f"  {human(r['size_bytes']):>12}  {r['path']}")


def main():
    cwd = Path.cwd()
    zip_path = download(URL, cwd / ZIP_NAME)
    out_dir = cwd / OUT_DIR
    try:
        extract(zip_path, out_dir)
        df = inventory(out_dir)
    except RuntimeError as e:
        print(f"[解压] 未解压: {e}\n[清单] 改为根据 zip 目录生成清单")
        df = zip_inventory(zip_path)
    df.to_csv(cwd / MANIFEST, index=False, encoding="utf-8-sig")
    print(f"\n[清单] 已保存: {cwd / MANIFEST}")
    report(df)
    if out_dir.exists() and (df["ext"] == ".zip").any() and (out_dir / df.loc[df["ext"] == ".zip", "path"].iloc[0]).exists():
        nz = nested_zip_inventory(out_dir, df)
        nz.to_csv(cwd / "dropbox_nested_zip_manifest.csv", index=False, encoding="utf-8-sig")
        report_nested(nz)


if __name__ == "__main__":
    main()
