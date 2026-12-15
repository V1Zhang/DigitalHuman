import requests
import random

SERVER_BASE = "http://127.0.0.1:8010"
global_session_id = None
_seq = 1


def get_active_session():
    resp = requests.get(f"{SERVER_BASE}/api/sessions", timeout=8)
    j = resp.json()
    return j["data"]["active_sessionid"]


def init_choice(session_id, graph_id="daily_chat"):
    return requests.post(
        f"{SERVER_BASE}/choice/init",
        json={"sessionid": session_id, "graph_id": graph_id},
        timeout=8
    ).json()


def fetch_choices(session_id):
    r = requests.post(f"{SERVER_BASE}/choice/state", json={"sessionid": session_id}, timeout=6)
    data = r.json()["data"]
    return data["choices"]


def send_choice_idx(session_id, idx: int):
    """根据下标(0,1,2)发送选择"""
    global _seq
    choices = fetch_choices(session_id)
    if idx >= len(choices):
        print(f"下标越界！idx={idx}")
        return False
    cid = choices[idx]["choice_id"]
    payload = {
        "sessionid": session_id,
        "choice_id": cid,
        "interrupt": True,
        "client_seq": _seq
    }
    _seq += 1
    resp = requests.post(f"{SERVER_BASE}/choice/select", json=payload, timeout=8)
    return resp.json()


def step_random_action(session_id):
    """
    1. 获取当前页面选项
    2. 打印全部三个选项文本与id
    3. random随机选一个下标提交到后端，触发数字人TTS+视频
    """
    choices = fetch_choices(session_id)
    print("\n========== 当前可选择分支 ==========")
    for i, opt in enumerate(choices):
        print(f"[{i}]  text: {opt['choice_text']:25} | id:{opt['choice_id']}")

    # 随机选下标
    rand_idx = random.randint(0, len(choices)-1)
    print(f"\n>> 随机选择下标 = {rand_idx}")
    ret = send_choice_idx(session_id, rand_idx)
    print(f">> backend return state_version:{ret['data']['state_version']}")
    return ret


if __name__ == "__main__":
    sess_id = get_active_session()
    print(f"Got active session: {sess_id}")
    init_choice(sess_id, "daily_chat")

    # 单次随机一步
    # step_random_action(sess_id)

    # 如果想要循环不断随机跑对话，打开下面循环：
    import time
    for _ in range(12):
        step_random_action(sess_id)
        time.sleep(7)   # 等待数字人说完再下一步
