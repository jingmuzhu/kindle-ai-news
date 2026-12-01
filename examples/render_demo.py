"""Render the bundled synthetic snapshot into a directory Git ignores."""

import sys
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import ai_news_reader
import generate_dashboard


def main():
    output = PROJECT / "demo-output"
    output.mkdir(exist_ok=True)
    ai_news_reader.OUTPUT = Path(__file__).with_name("dashboard.example.json")
    generate_dashboard.OUTPUT = output / "dashboard.png"
    generate_dashboard.TEMP = output / "dashboard_temp.png"
    generate_dashboard.generate_dashboard()
    print(generate_dashboard.OUTPUT)


if __name__ == "__main__":
    main()
