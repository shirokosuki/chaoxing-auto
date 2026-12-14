import sys


def check():
    print(f"Python: {sys.version}")
    
    try:
        import PySide6
        print(f"PySide6: {PySide6.__version__}")
    except ImportError as e:
        print(f"PySide6 not installed: {e}")
        return 1
    
    try:
        import playwright
        print("Playwright: installed")
    except ImportError as e:
        print(f"Playwright not installed: {e}")
        return 1
    
    try:
        import pydantic
        print(f"Pydantic: {pydantic.__version__}")
    except ImportError as e:
        print(f"Pydantic not installed: {e}")
        return 1
    
    try:
        import loguru
        print("Loguru: installed")
    except ImportError as e:
        print(f"Loguru not installed: {e}")
        return 1
    
    try:
        import PyInstaller
        print("PyInstaller: installed")
    except ImportError as e:
        print(f"PyInstaller not installed: {e}")
        return 1
    
    print("\nAll required packages are available.")
    return 0


if __name__ == "__main__":
    sys.exit(check())
