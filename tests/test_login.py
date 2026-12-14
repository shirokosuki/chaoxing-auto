import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.auth import AuthManager


def main():
    auth = AuthManager(storage_path="data/auth.json")
    print("即将打开学习通登录页面，请在浏览器中完成登录。")
    print("登录成功后，浏览器会自动关闭，Cookie 将保存到 data/auth.json。")
    print("按 Ctrl+C 可取消。\n")
    
    try:
        success = auth.login_interactive(headless=False)
        if success:
            print("登录状态已保存。")
            return 0
        else:
            print("未能保存有效登录状态。")
            return 1
    except KeyboardInterrupt:
        print("用户取消。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
