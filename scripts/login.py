import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.auth import AuthManager


def main():
    auth = AuthManager(storage_path="data/auth.json")
    print("===============================================")
    print("学习通自动作业助手 - 登录工具")
    print("===============================================")
    print("1. 程序将打开一个浏览器窗口")
    print("2. 请在浏览器中完成学习通登录（支持账号/二维码）")
    print("3. 登录成功后，程序会自动保存 Cookie 并关闭浏览器")
    print("4. 之后即可使用主程序自动处理作业")
    print("===============================================\n")
    
    try:
        success = auth.login_interactive(headless=False)
        if success:
            print("\n[成功] 登录状态已保存，可以关闭本窗口。")
            return 0
        else:
            print("\n[失败] 未能获取有效登录状态，请重试。")
            return 1
    except KeyboardInterrupt:
        print("\n[取消] 用户取消了登录。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
