import ast
import subprocess
import sys
from pathlib import Path
import CONFIG
import results_manager
from strategy_resolver import analysis_compatibility, resolve_strategy


def get_class_name_from_file(file_path):
    """Return one syntactic strategy class name for upload/list previews.

    Queue admission never trusts this preview; ``analyze_strategy`` performs
    authoritative Freqtrade resolution before a job can be created.
    """
    try:
        tree = ast.parse(Path(file_path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return None
    names = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {
            base.id if isinstance(base, ast.Name) else base.attr
            for base in node.bases
            if isinstance(base, (ast.Name, ast.Attribute))
        }
        if "IStrategy" in bases:
            names.append(node.name)
    return names[0] if len(names) == 1 else None

def analyze_strategy(strategy_input):
    """Resolve effective strategy behavior through Freqtrade itself."""
    manifest = resolve_strategy(strategy_input)
    print(f"Resolved strategy file: {manifest['strategy_file']}")
    print(f"Resolved strategy class: {manifest['strategy_name']}")
    return analysis_compatibility(manifest)

def run_backtest_interactive(strategy_input=None, dry_run=False):
    if not strategy_input:
        strategy_input = input("Enter the strategy filename (e.g. MyStrat.py) or class name: ").strip()
    
    if not strategy_input:
        print("No input provided. Exiting.")
        return

    # Analyze strategy and get real name
    analysis = analyze_strategy(strategy_input)
    
    if not analysis:
        return

    strategy_name = analysis.get("strategy_name")
    if not strategy_name:
         print("Error: Could not determine strategy name.")
         return

    print(f"Strategy: {strategy_name}")
    
    # Select config based on can_short
    if analysis["can_short"]:
        config_path = CONFIG.futures_cfg
        print(f"Detected 'can_short = True'. Using Futures config: {config_path}")
    else:
        config_path = CONFIG.spot_cfg
        print(f"Using Spot config: {config_path}")

    # Warn about trailing stop
    if analysis["trailing_stop"]:
        print("\n" + "!"*50)
        print("WARNING: 'trailing_stop = True' detected.")
        print("Backtests might lead to overly optimistic results!")
        print("!"*50 + "\n")

    # Determine timeframes to run
    if analysis["has_informative"]:
        print("Detected informative timeframe usage. Running single backtest with strategy's timeframe.")
        timeframes_to_run = [None] # None indicates we shouldn't pass --timeframe
    else:
        print(f"Timeframes: {CONFIG.bt_tf}")
        timeframes_to_run = CONFIG.bt_tf

    print(f"Timerange: {CONFIG.bt_tr}")
    
    # Verify freqtrade venv python exists
    ft_python = Path(CONFIG.ft_dir) / ".venv" / "bin" / "python"
    if not ft_python.exists() and not dry_run:
        print(f"Error: Freqtrade python not found at {ft_python}")
        return

    for tf in timeframes_to_run:
        print(f"\n{'='*50}")
        if tf:
            print(f"Starting backtest for strategy: {strategy_name} on timeframe: {tf}")
        else:
            print(f"Starting backtest for strategy: {strategy_name} (Strategy Default Timeframe)")
        print(f"{'='*50}")
        
        cmd = [
            str(ft_python),
            str(Path(CONFIG.ft_dir) / ".venv" / "bin" / "freqtrade"),
            "backtesting",
            "-c", config_path,
            "--userdir", CONFIG.user_data_dir,
            "--datadir", f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
            "--timerange", CONFIG.bt_tr,
            "--strategy-path", CONFIG.strategies_dir,
            "--strategy", strategy_name
        ]
        
        if tf:
            cmd.extend(["--timeframe", tf])

        # Use intra-candle simulation if enabled and timeframe is higher than detail timeframe
        if CONFIG.use_timeframe_detail and tf and str(tf).lower() != str(CONFIG.timeframe_detail).lower():
            cmd.extend(["--timeframe-detail", CONFIG.timeframe_detail])
        
        # Print command for verification
        print(f"Executing: {' '.join(cmd)}")
        
        if not dry_run:
            try:
                subprocess.run(cmd, check=True)
                print("Backtest finished. Processing results...")
                results_manager.process_latest_result()
            except subprocess.CalledProcessError as e:
                print(f"Error running backtest for {strategy_name}: {e}")
            except KeyboardInterrupt:
                print("\nBacktest interrupted by user.")
                sys.exit(0)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run Freqtrade backtests.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without executing them.")
    parser.add_argument("--strategy", type=str, help="Strategy filename or class name to backtest.")
    args = parser.parse_args()
    
    run_backtest_interactive(strategy_input=args.strategy, dry_run=args.dry_run)
