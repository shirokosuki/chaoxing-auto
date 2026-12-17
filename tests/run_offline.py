"""Run the independent offline suites in fresh interpreters, without a user account."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


SUITES = (
    "test_db", "test_config", "test_factory_local", "test_llm_retry",
    "test_review_answer", "test_choice_answers", "test_assignment_choices",
    "test_safe_config", "test_selection_safe",
    "test_engine_controls", "test_ui_smoke", "test_ui_tabs", "test_desktop_session",
    "test_phase8", "test_answer_history", "test_latex", "test_portable_zip",
    "test_video_storage", "test_video_browser", "test_video_media", "test_video_ui",
    "test_video_runner", "test_video_plugin", "test_video_window", "test_video_audio",
    "test_semester_ui", "test_semester_integration",
    "test_glyphs", "test_chapter_actions", "test_chapter_runner", "test_chapter_media",
    "test_chapter_forms", "test_chapter_ui", "test_chapter_session", "test_video_batch", "test_bbs_detail",
    "test_bbs_flow",
)


def main():
    root = Path(__file__).resolve().parents[1]
    failed = []
    with tempfile.TemporaryDirectory() as temp:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TMP=temp, TEMP=temp,
                   TMPDIR=temp, PYTHONUTF8="1", LLM_PROVIDER="", LLM_MODEL="")
        for name in SUITES:
            script = root / "tests" / (name + ".py")
            result = subprocess.run([sys.executable, "-B", str(script)], cwd=root, env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=150 if name in {"test_video_browser", "test_chapter_media",
                                                            "test_chapter_forms"} else 60)
            if result.returncode:
                print(result.stdout, result.stderr)
                failed.append(name)
            print(f"{'FAIL' if result.returncode else 'PASS'} {name}", flush=True)
    print(f"{len(SUITES) - len(failed)} / {len(SUITES)} test suites passed")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
