"""查本机有没有百炼 API Key（只报来源，不显示内容）。

  python check_key.py            # 有：打印来源，退出码 0；没有：打印引导文案，退出码 3
  python check_key.py --lock     # 把默认密钥文件设为仅当前用户可读（Windows 用 icacls）

保存新密钥的做法见 references/voice/guide.md 第 0 步：用户同意后，用 Write 工具写入默认密钥文件，再运行 --lock。
"""
import argparse
import json
import os
import subprocess
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import _cli  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C
import doubao as B


def lock(p):
    if not os.path.isfile(p):
        print("默认密钥文件不存在：", p)
        return 1
    if os.name == "nt":
        user = os.environ.get("USERNAME", "")
        subprocess.run(["icacls", p, "/inheritance:r", "/grant:r", f"{user}:F"], check=True, capture_output=True)
    else:
        os.chmod(p, 0o600)
    print("已限制为仅当前用户可读：", p)
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("bailian", B.PROVIDER), default="bailian")
    parser.add_argument("--lock", action="store_true")
    args = parser.parse_args()
    doubao = args.provider == B.PROVIDER
    if args.lock:
        sys.exit(lock(B.KEY_FILE if doubao else C.DEFAULT_KEY_FILE))
    key, src = B.find_key() if doubao else C.find_key()
    if key:
        print(json.dumps({"found": True, "source": src}, ensure_ascii=False))
        _cli.report(found=True, source=src)
        sys.exit(_cli.OK)
    _cli.report(found=False)
    _cli.fail(_cli.NO_KEY, "缺豆包语音 API Key。获取地址：" + B.KEY_PAGE if doubao else C.GUIDE_TEXT)


if __name__ == "__main__":
    _cli.run(main)
