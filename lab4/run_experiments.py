import argparse
from pathlib import Path

from engine.experiments import ROOT, run_experiments


def main():
    parser = argparse.ArgumentParser(description="Серия диверсионных испытаний МАС")
    parser.add_argument("--seeds", type=int, default=30)
    parser.add_argument("--output", type=Path, default=ROOT / "results/lr4")
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("Число seed должно быть положительным")
    run_experiments(args.output, range(args.seeds))
    print(f"Результаты: {args.output.resolve()}")


if __name__ == "__main__":
    main()
