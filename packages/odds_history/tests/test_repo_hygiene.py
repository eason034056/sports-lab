from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_gitignore_blocks_raw_downloads_and_data_files():
    text = (ROOT / ".gitignore").read_text()
    for needle in ("odds-history-raw/", "*.parquet", "*.csv", "*.jsonl", ".env"):
        assert needle in text
