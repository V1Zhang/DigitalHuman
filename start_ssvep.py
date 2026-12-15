"""Start the local dashboard and attach the CGX decoder when its inputs are ready."""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import webbrowser

import requests
from pylsl import resolve_streams

from ssvep_eeg import select_eeg_streams


ROOT = Path(__file__).resolve().parent
DEMO = ROOT / "Live_demo"


def sessions(http, server):
    response = http.get(server + "/api/sessions", timeout=2)
    response.raise_for_status()
    result = response.json()
    if result.get("code") != 0 or not isinstance(result.get("data"), dict):
        raise ValueError("数字人会话接口未就绪")
    return result["data"]


def find_eeg(args):
    return select_eeg_streams(
        resolve_streams(wait_time=2), args.stream_name, args.hostname
    )


def open_cgx():
    executable = os.environ.get("CGX_ACQUISITION_EXE")
    if os.name != "nt" or not executable:
        return
    cgx_app = Path(executable).expanduser().resolve()
    if not cgx_app.is_file():
        print(f"CGX_ACQUISITION_EXE 路径无效，请手动打开 CGX Acquisition。{cgx_app}", flush=True)
        return
    running = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {cgx_app.name}", "/NH"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    if running.returncode == 0 and os.fsencode(cgx_app.name).lower() not in running.stdout.lower():
        try:
            subprocess.Popen([str(cgx_app)], cwd=cgx_app.parent)
        except OSError as exc:
            print(f"请手动打开 CGX Acquisition（{exc}）。", flush=True)


def stop_child(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def wait_dashboard(process, http, server, log_path):
    for _ in range(180):
        if process.poll() is not None:
            raise RuntimeError(f"数字人启动失败（退出码 {process.returncode}）。查看 {log_path}")
        try:
            sessions(http, server)
            return
        except (requests.RequestException, ValueError):
            time.sleep(1)
    raise RuntimeError(f"数字人服务等待超时。查看 {log_path}")


def start_decoder(http, server, args, process, log_path):
    last_notice = None
    while process.poll() is None:
        try:
            sid = sessions(http, server).get("active_sessionid")
        except (requests.RequestException, ValueError):
            time.sleep(2)
            continue
        if not sid:
            notice = "等待数字人连接。请在网页点击「开始连接」。"
        else:
            available, candidates = find_eeg(args)
            if len(candidates) == 1:
                stream = candidates[0]
                print(f"发现 EEG {stream.name()}，开始连接会话 {sid}。", flush=True)
                command = [
                    sys.executable, "-B", "-u", "ssvep_online.py",
                    "--server", server, "--session-id", str(sid),
                    "--stream-name", stream.name(), "--hostname", stream.hostname(),
                    "--no-fallback",
                ]
                if args.channels:
                    command.extend(["--channels", args.channels])
                decoder = subprocess.Popen(command, cwd=ROOT)
                try:
                    while process.poll() is None and decoder.poll() is None:
                        try:
                            current = sessions(http, server).get("active_sessionid")
                        except (requests.RequestException, ValueError):
                            current = sid
                        if current != sid:
                            break
                        time.sleep(1)
                finally:
                    stop_child(decoder)
                print("解码器已退出或网页会话已切换，正在等待重新连接。", flush=True)
                time.sleep(3)
                last_notice = None
                continue
            names = ", ".join(f"{item.name()}@{item.hostname()}" for item in available) or "无"
            notice = f"等待唯一的 CGX EEG 流。当前 EEG 流 {names}。请在 CGX 中启动 LSL 输出。"
        if notice != last_notice:
            print(notice, flush=True)
            last_notice = notice
        time.sleep(2)
    raise RuntimeError(f"数字人服务已退出（退出码 {process.returncode}）。查看 {log_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--stream-name", help="精确的 CGX LSL EEG 流名称")
    parser.add_argument("--hostname", help="多个 EEG 流同名时指定发送端")
    parser.add_argument("--channels", help="逗号分隔的通道标签或从 1 开始的序号")
    parser.add_argument("--check", action="store_true", help="检查资源和 EEG 流后退出")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 必须在 1–65535 内")
    backend = [sys.executable, "-B", "-u", "start_avatarforcing.py", "--port", str(args.port)]
    if args.check:
        subprocess.run([*backend, "--validate-only"], cwd=DEMO, check=True)
        available, candidates = find_eeg(args)
        print("可见的 EEG 流", [(s.name(), s.hostname(), s.nominal_srate()) for s in available])
        print(f"匹配的 CGX EEG 流数 {len(candidates)}。")
        return

    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", args.port))
        except OSError as exc:
            raise RuntimeError(f"端口 {args.port} 已被占用，请关闭旧实例或指定 --port 8011。") from exc

    server = f"http://127.0.0.1:{args.port}"
    log_path = DEMO / "logs" / f"ssvep_avatar_{args.port}.log"
    log_path.parent.mkdir(exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log, requests.Session() as http:
        http.trust_env = False
        process = subprocess.Popen(backend, cwd=DEMO, stdout=log, stderr=subprocess.STDOUT)
        try:
            print(f"正在启动数字人。启动日志 {log_path}", flush=True)
            open_cgx()
            wait_dashboard(process, http, server, log_path)
            url = server + "/dashboard.html"
            print(f"控制台 {url}。点击「开始连接」和「开始选项对话」，等到分屏显示三个选项后开启闪烁。", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            start_decoder(http, server, args, process, log_path)
        finally:
            stop_child(process)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已停止本次启动的数字人与解码器。", flush=True)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError, requests.RequestException) as exc:
        sys.exit(f"[SSVEP] {exc}")
