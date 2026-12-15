"""Package or install the runtime files distributed with the SSVEP demo."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZIP_STORED, BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parent / "Live_demo"
DEFAULT_BUNDLE = ROOT / "release" / "artifacts" / "ssvep-assets-v1.zip"
WAV2VEC = Path("AvatarForcing/pretrained_dir/wav2vec2-base-960h")


def asset_inventory():
    release = json.loads((ROOT / "release/avatarforcing/manifest.json").read_text(encoding="utf-8"))
    weights = {
        Path(item["path"]): (item["bytes"], item["sha256"])
        for item in release["weights"]
    }
    graph = json.loads((ROOT / "assets/daily_chat_playable_nodes.json").read_text(encoding="utf-8"))
    nodes = [item["node_id"] for item in graph["nodes"] if item.get("enabled", True)]
    if any(not isinstance(node, str) or Path(node).name != node or node in {"", ".", ".."} for node in nodes):
        raise ValueError("无效的对话节点名")
    voice_cache = Path("cache/avatarforcing_tts")
    configs = [WAV2VEC / name for name in ("config.json", "preprocessor_config.json", "vocab.json")]
    voices = [voice_cache / group / f"{node}.npy" for group in ("female", "male") for node in nodes]
    return [*weights, *configs, *voices], weights


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(base, files, weights):
    missing = [str(rel) for rel in files if not (base / rel).is_file()]
    if missing:
        shown = "\n".join(missing[:6])
        raise ValueError(f"运行资源缺少 {len(missing)} 个文件，请安装发布资源包。\n{shown}")
    for relative, (size, expected) in weights.items():
        actual = base / relative
        if actual.stat().st_size != size or sha256(actual) != expected:
            raise ValueError(f"模型权重与发布清单不符 {relative}")


def pack(bundle, files):
    bundle.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=bundle.parent) as folder:
        staged = Path(folder) / bundle.name
        with ZipFile(staged, "w", compression=ZIP_STORED) as archive:
            for relative in files:
                archive.write(ROOT / relative, relative.as_posix())
        staged.replace(bundle)
    print(f"已打包 {bundle}（{bundle.stat().st_size:,} 字节）")


def install(bundle, files, weights):
    allowed = {relative.as_posix() for relative in files}
    with ZipFile(bundle) as archive, tempfile.TemporaryDirectory(dir=ROOT) as folder:
        members = archive.namelist()
        if len(members) != len(allowed) or set(members) != allowed:
            raise ValueError("ZIP 内容与本项目资源清单不匹配")
        base = Path(folder)
        for relative in files:
            name = relative.as_posix()
            info = archive.getinfo(name)
            expected_size = weights.get(relative, (None, ""))[0]
            if ((expected_size is not None and info.file_size != expected_size)
                    or (expected_size is None and not 0 < info.file_size <= 8 * 1024 * 1024)):
                raise ValueError(f"资源大小异常 {name}")
            target = base / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
        verify(base, files, weights)
        for relative in files:
            dest = ROOT / relative
            if not dest.resolve().is_relative_to(ROOT):
                raise ValueError(f"资源路径指向项目外部 {dest}")
        for relative in files:
            dest = ROOT / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            (base / relative).replace(dest)
    print(f"已在项目目录安装 {len(files)} 个资源")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--pack", nargs="?", type=Path, const=DEFAULT_BUNDLE, help="导出 ZIP 资源包")
    action.add_argument("--install", type=Path, help="安装 ZIP 资源包")
    args = parser.parse_args()
    files, weights = asset_inventory()
    if args.install:
        install(args.install.resolve(), files, weights)
    else:
        verify(ROOT, files, weights)
        print(f"项目资源核验通过，共 {len(files)} 个文件，{len(weights)} 份权重通过 SHA256 校验。")
        if args.pack:
            pack(args.pack.resolve(), files)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        sys.exit(f"[资源] {exc}")
