"""Safely extract human-readable Freqtrade rules without executing strategy code."""

from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any


SETTING_NAMES = (
    "timeframe", "can_short", "minimal_roi", "stoploss", "trailing_stop",
    "trailing_stop_positive", "trailing_stop_positive_offset",
    "trailing_only_offset_is_reached", "use_exit_signal", "exit_profit_only",
    "ignore_roi_if_entry_signal", "startup_candle_count", "process_only_new_candles",
    "order_types", "order_time_in_force",
)
RESULT_SETTING_NAMES = (
    "timeframe", "minimal_roi", "stoploss", "trailing_stop",
    "trailing_stop_positive", "trailing_stop_positive_offset",
    "trailing_only_offset_is_reached", "use_exit_signal", "exit_profit_only",
    "ignore_roi_if_entry_signal", "use_custom_stoploss", "trading_mode",
)
CONFIG_SETTING_NAMES = ("trading_mode", "margin_mode", "stake_currency")
PARAMETER_TYPES = {
    "IntParameter", "DecimalParameter", "RealParameter", "BooleanParameter",
    "CategoricalParameter",
}


def resolve_archived_path(stored_path: str | None, archive_dir: str | Path | None) -> Path | None:
    """Resolve a stored production/development path by basename when installations differ."""
    if not stored_path:
        return None
    stored = Path(stored_path)
    if stored.is_file():
        return stored
    candidate = Path(archive_dir) / stored.name if archive_dir else None
    return candidate if candidate and candidate.is_file() else None


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _target_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return None


def _source(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except (AttributeError, ValueError):
        return ""


def _dataframe_output(target: ast.AST) -> str | None:
    if not isinstance(target, ast.Subscript) or not isinstance(target.value, ast.Name):
        return None
    if target.value.id != "dataframe":
        return None
    value = _literal(target.slice)
    return str(value) if value is not None else _source(target.slice)


def _first_indicator_call(node: ast.AST) -> ast.Call | None:
    ignored = {"reduce", "range", "int", "float", "bool", "str"}
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and _call_name(child.func).split(".")[-1] not in ignored:
            return child
    return None


def _extract_parameters(class_node: ast.ClassDef) -> tuple[list[dict], dict[str, Any]]:
    parameters, defaults = [], {}
    for statement in class_node.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        target = statement.targets[0] if isinstance(statement, ast.Assign) else statement.target
        value = statement.value
        name = _target_name(target)
        if not name or not isinstance(value, ast.Call):
            continue
        parameter_type = _call_name(value.func).split(".")[-1]
        if parameter_type not in PARAMETER_TYPES:
            continue
        keywords = {item.arg: _literal(item.value) for item in value.keywords if item.arg}
        default = keywords.get("default")
        defaults[name] = default
        parameters.append({
            "name": name,
            "type": parameter_type,
            "minimum": _literal(value.args[0]) if value.args else None,
            "maximum": _literal(value.args[1]) if len(value.args) > 1 else None,
            "choices": _literal(value.args[0]) if parameter_type == "CategoricalParameter" and value.args else None,
            "default": default,
            "space": keywords.get("space"),
            "optimize": keywords.get("optimize"),
            "load": keywords.get("load"),
        })
    return parameters, defaults


def _extract_indicators(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict]:
    indicators = []
    for statement in ast.walk(function):
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        output = next((_dataframe_output(target) for target in targets if _dataframe_output(target)), None)
        if not output or statement.value is None:
            continue
        call = _first_indicator_call(statement.value)
        if not call:
            continue
        settings = []
        settings.extend(_source(arg) for arg in call.args)
        settings.extend(f"{kw.arg}={_source(kw.value)}" for kw in call.keywords if kw.arg)
        indicators.append({
            "output": output,
            "indicator": _call_name(call.func),
            "settings": settings,
            "expression": _source(statement.value),
        })
    unique = {}
    for item in indicators:
        unique[(item["output"], item["indicator"], tuple(item["settings"]))] = item
    return list(unique.values())


def _signal_from_loc_target(target: ast.AST) -> str | None:
    if not isinstance(target, ast.Subscript) or not isinstance(target.value, ast.Attribute):
        return None
    if target.value.attr != "loc":
        return None
    slice_node = target.slice
    if isinstance(slice_node, ast.Tuple) and len(slice_node.elts) >= 2:
        signal = _literal(slice_node.elts[1])
        if isinstance(signal, str):
            return signal
        if isinstance(signal, (list, tuple)):
            return ", ".join(map(str, signal))
    return None


def _extract_rules(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict]:
    appended = []
    rules = []
    for node in ast.walk(function):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append" and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "conditions" and node.args):
            appended.append(_source(node.args[0]))
    for node in ast.walk(function):
        if not isinstance(node, ast.Assign):
            continue
        signal = next((_signal_from_loc_target(target) for target in node.targets
                       if _signal_from_loc_target(target)), None)
        if not signal:
            continue
        loc_target = next(target for target in node.targets if _signal_from_loc_target(target))
        condition = loc_target.slice.elts[0] if isinstance(loc_target.slice, ast.Tuple) else None
        expression = _source(condition) if condition is not None else ""
        if "conditions" in expression and appended:
            for item in appended:
                rules.append({"signal": signal, "expression": item, "function": function.name})
        else:
            rules.append({"signal": signal, "expression": expression, "function": function.name})
    return rules


def _friendly_name(value: str) -> str:
    return value.replace("_", " ").strip()


def _indicator_name(value: str) -> str:
    short = value.split(".")[-1]
    known = {"ema", "sma", "rsi", "atr", "macd", "adx", "mfi", "roc", "bbands"}
    return short.upper() if short.lower() in known else _friendly_name(short)


def _describe_expression(expression: str) -> str:
    """Translate common dataframe signal expressions into conservative readable prose."""
    try:
        root = ast.parse(expression, mode="eval").body
    except (SyntaxError, ValueError):
        return _friendly_name(expression)

    def describe(node: ast.AST) -> str:
        if isinstance(node, ast.Subscript):
            if isinstance(node.value, ast.Name) and node.value.id == "dataframe":
                column = _literal(node.slice)
                return f"the {_friendly_name(str(column))} value"
            return _source(node)
        if isinstance(node, ast.Attribute):
            if (node.attr == "value" and isinstance(node.value, ast.Attribute)
                    and isinstance(node.value.value, ast.Name) and node.value.value.id == "self"):
                return f"the configured {_friendly_name(node.value.attr)} parameter"
            return _friendly_name(_source(node))
        if isinstance(node, ast.Name):
            return _friendly_name(node.id)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return "enabled" if node.value else "disabled"
            return str(node.value)
        if isinstance(node, ast.BoolOp):
            joiner = " and " if isinstance(node.op, ast.And) else " or "
            return joiner.join(describe(item) for item in node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitAnd, ast.BitOr)):
            joiner = " and " if isinstance(node.op, ast.BitAnd) else " or "
            return f"{describe(node.left)}{joiner}{describe(node.right)}"
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, (ast.Not, ast.Invert)):
                return f"not {describe(node.operand)}"
            if isinstance(node.op, ast.USub):
                return f"minus {describe(node.operand)}"
        if isinstance(node, ast.Compare):
            operators = {
                ast.Gt: "is above", ast.GtE: "is at or above",
                ast.Lt: "is below", ast.LtE: "is at or below",
                ast.Eq: "equals", ast.NotEq: "does not equal",
                ast.In: "is in", ast.NotIn: "is not in",
            }
            parts = [describe(node.left)]
            for operator, comparator in zip(node.ops, node.comparators):
                parts.append(f"{operators.get(type(operator), 'is compared with')} {describe(comparator)}")
            return " ".join(parts)
        if isinstance(node, ast.Call):
            name = _call_name(node.func).split(".")[-1]
            arguments = [describe(item) for item in node.args]
            if name == "crossed_above" and len(arguments) >= 2:
                return f"{arguments[0]} crosses above {arguments[1]}"
            if name == "crossed_below" and len(arguments) >= 2:
                return f"{arguments[0]} crosses below {arguments[1]}"
            rendered = ", ".join(arguments)
            return f"{_friendly_name(name)} is satisfied{f' for {rendered}' if rendered else ''}"
        return _friendly_name(_source(node))

    return describe(root).strip()


def _percent(value: Any) -> str:
    try:
        return f"{abs(float(value)) * 100:g}%"
    except (TypeError, ValueError):
        return str(value)


def build_strategy_rules_narrative(rules: dict) -> list[dict]:
    """Build readable deterministic sections from parsed strategy facts."""
    settings = {item["name"]: item.get("value") for item in rules.get("settings", [])}
    sections = []

    overview = []
    timeframe = settings.get("timeframe")
    if timeframe:
        overview.append(f"This strategy evaluates signals on {timeframe} candles.")
    mode = settings.get("trading_mode")
    margin = settings.get("margin_mode")
    if mode:
        market = f" in {margin} margin mode" if margin and str(mode) == "futures" else ""
        overview.append(f"The archived Freqtrade configuration ran it in {mode} mode{market}.")
    if settings.get("can_short") is True:
        overview.append("The strategy explicitly supports both long and short signals.")
    elif settings.get("can_short") is False:
        overview.append("The strategy does not declare short-selling support, so its signals are long-only.")
    if settings.get("stake_currency"):
        overview.append(f"Its configured stake currency is {settings['stake_currency']}.")
    if overview:
        sections.append({"heading": "Trading setup", "paragraphs": [" ".join(overview)]})

    risk = []
    if settings.get("stoploss") is not None:
        risk.append(f"The hard stop-loss is {_percent(settings['stoploss'])} below the entry price.")
    roi = settings.get("minimal_roi")
    if isinstance(roi, dict) and roi:
        steps = []
        for minute, return_ratio in roi.items():
            timing = "from entry" if str(minute) == "0" else f"after {minute} minutes"
            steps.append(f"{_percent(return_ratio)} {timing}")
        risk.append("The minimum ROI schedule asks for " + ", then ".join(steps) + ".")
    if settings.get("trailing_stop") is True:
        detail = "Trailing stop is enabled"
        if settings.get("trailing_stop_positive") is not None:
            detail += f" with a {_percent(settings['trailing_stop_positive'])} positive distance"
        if settings.get("trailing_stop_positive_offset") is not None:
            detail += f" after a {_percent(settings['trailing_stop_positive_offset'])} offset"
        risk.append(detail + ".")
    elif settings.get("trailing_stop") is False:
        risk.append("Trailing stop is disabled.")
    if settings.get("use_exit_signal") is False:
        risk.append("Strategy exit signals are disabled, leaving ROI and stop-loss rules to close trades.")
    if risk:
        sections.append({"heading": "Profit taking and risk controls", "paragraphs": [" ".join(risk)]})

    indicator_sentences = []
    for item in rules.get("indicators", []):
        settings_text = []
        for raw in item.get("settings", []):
            if "=" in raw:
                name, value = raw.split("=", 1)
                settings_text.append(f"{_friendly_name(name)} uses {_describe_expression(value)}")
            else:
                settings_text.append(_describe_expression(raw))
        detail = f" as {_friendly_name(item['output'])}" if item.get("output") else ""
        sentence = f"It calculates {_indicator_name(item['indicator'])}{detail}"
        if settings_text:
            sentence += ", where " + " and ".join(settings_text)
        indicator_sentences.append(sentence + ".")
    parameter_sentences = []
    for item in rules.get("parameters", []):
        name = _friendly_name(item["name"])
        sentence = f"The {name} parameter defaults to {item.get('default')}"
        if item.get("choices") is not None:
            sentence += f" and allows {item['choices']}"
        elif item.get("minimum") is not None or item.get("maximum") is not None:
            sentence += f" within a range from {item.get('minimum')} to {item.get('maximum')}"
        if item.get("space"):
            sentence += f" for the {item['space']} rules"
        parameter_sentences.append(sentence + ".")
    if indicator_sentences or parameter_sentences:
        sections.append({
            "heading": "Indicators and parameters",
            "paragraphs": [" ".join(indicator_sentences + parameter_sentences)],
        })

    for key, heading, prefix in (
        ("entry_rules", "Entry rules", "A trade entry is signalled when"),
        ("exit_rules", "Exit rules", "A strategy exit is signalled when"),
    ):
        paragraphs = []
        for index, item in enumerate(rules.get(key, []), 1):
            direction = _friendly_name(item.get("signal", "signal"))
            paragraphs.append(
                f"Rule {index} ({direction}): {prefix} {_describe_expression(item.get('expression', ''))}."
            )
        if paragraphs:
            sections.append({"heading": heading, "paragraphs": paragraphs})

    if not sections:
        sections.append({
            "heading": "Parsed strategy information",
            "paragraphs": ["No static settings or signal conditions could be expressed as narrative."],
        })
    return sections


_REVIEW_CALLBACKS = (
    "populate_indicators", "populate_entry_trend", "populate_exit_trend",
    "populate_buy_trend", "populate_sell_trend", "custom_exit", "custom_sell",
    "custom_stoploss", "custom_stake_amount", "adjust_trade_position", "leverage",
    "confirm_trade_entry", "confirm_trade_exit", "informative_pairs", "bot_loop_start",
    "custom_entry_price", "custom_exit_price", "check_entry_timeout", "check_exit_timeout",
)
_PUBLIC_CODE_STRINGS = frozenset({
    "open", "high", "low", "close", "volume", "date", "enter_long", "enter_short",
    "exit_long", "exit_short", "enter_tag", "exit_tag", "buy", "sell", "long", "short",
})


class _RedactReviewLiterals(ast.NodeTransformer):
    def __init__(self):
        self.aliases = {}

    def visit_Constant(self, node):
        if isinstance(node.value, bytes) or (
            isinstance(node.value, str) and node.value not in _PUBLIC_CODE_STRINGS
        ):
            alias = self.aliases.setdefault(node.value, f"<literal {len(self.aliases) + 1}>")
            return ast.copy_location(ast.Constant(value=alias), node)
        return node


def _review_excerpts(tree, methods):
    """Select bounded callback and directly referenced helper excerpts."""
    callbacks = {name: methods[name] for name in _REVIEW_CALLBACKS if name in methods}
    for name, node in methods.items():
        if any(_call_name(getattr(decorator, "func", decorator)).split(".")[-1] == "informative"
               for decorator in node.decorator_list):
            callbacks.setdefault(name, node)
    functions = {node.name: node for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    candidates = dict(callbacks)
    for callback in callbacks.values():
        for node in ast.walk(callback):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if name in functions:
                candidates.setdefault(name, functions[name])
            if name.startswith("self.") and name[5:] in methods:
                candidates.setdefault(name[5:], methods[name[5:]])

    excerpts = {}
    remaining = 12000
    redactor = _RedactReviewLiterals()
    for name, node in candidates.items():
        excerpt = ast.unparse(redactor.visit(deepcopy(node)))
        # Keep individual excerpts intact and let the review report omitted callbacks.
        if len(excerpt) > min(remaining, 5000):
            continue
        remaining -= len(excerpt)
        excerpts[name] = {"start_line": node.lineno, "end_line": node.end_lineno, "python": excerpt}
    if not excerpts:
        return {"status": "unavailable", "reason": "No supported callbacks fit the excerpt budget"}, {}
    return {
        "status": "partial" if len(excerpts) < len(candidates) else "available",
        "omitted_functions": [name for name in candidates if name not in excerpts],
        "scope": "Archived callbacks and selected direct helpers; nonstandard string literals are masked.",
    }, excerpts


def extract_strategy_rules(
    strategy_path: str | None,
    *,
    strategy_name: str | None = None,
    archive_dir: str | Path | None = None,
    result_path: str | None = None,
    result_archive_dir: str | Path | None = None,
    config_path: str | None = None,
    config_archive_dir: str | Path | None = None,
    require_strategy_match: bool = False,
    include_code_review: bool = False,
    expected_source_hash: str | None = None,
) -> dict:
    """Parse source and result artifacts into deterministic settings, indicators, and rules."""
    path = resolve_archived_path(strategy_path, archive_dir)
    if path is None:
        return {"status": "unavailable", "reason": "Archived strategy source is unavailable",
                "settings": [], "parameters": [], "indicators": [],
                "entry_rules": [], "exit_rules": []}
    try:
        source = path.read_bytes()
        if expected_source_hash and sha256(source).hexdigest() != expected_source_hash:
            return {"status": "unavailable", "reason": "Archived strategy checksum mismatch",
                    "settings": [], "parameters": [], "indicators": [],
                    "entry_rules": [], "exit_rules": []}
        tree = ast.parse(source.decode("utf-8", errors="replace"))
    except (OSError, SyntaxError) as exc:
        return {"status": "unavailable", "reason": f"Strategy source could not be parsed: {exc}",
                "settings": [], "parameters": [], "indicators": [],
                "entry_rules": [], "exit_rules": []}
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    class_node = next((node for node in classes if node.name == strategy_name), None)
    if class_node is None and not require_strategy_match:
        class_node = next((node for node in classes if any(
            _call_name(base).endswith("IStrategy") for base in node.bases)), None)
    if class_node is None:
        return {"status": "unavailable", "reason": "No Freqtrade strategy class was found",
                "settings": [], "parameters": [], "indicators": [],
                "entry_rules": [], "exit_rules": []}

    parameters, _defaults = _extract_parameters(class_node)
    settings_by_name = {}
    for statement in class_node.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        target = statement.targets[0] if isinstance(statement, ast.Assign) else statement.target
        name = _target_name(target)
        if name in SETTING_NAMES and statement.value is not None:
            value = _literal(statement.value)
            settings_by_name[name] = {"name": name, "value": value if value is not None else _source(statement.value),
                                      "source": "archived_strategy_source"}

    result_file = resolve_archived_path(result_path, result_archive_dir)
    if result_file:
        try:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
            result = (payload.get("strategy") or {}).get(strategy_name or class_node.name, {})
            for name in RESULT_SETTING_NAMES:
                if name in result:
                    settings_by_name[name] = {"name": name, "value": result[name],
                                              "source": "freqtrade_backtest_result"}
        except (OSError, ValueError, TypeError):
            pass

    config_file = resolve_archived_path(config_path, config_archive_dir)
    if config_file:
        try:
            config = json.loads(config_file.read_text(encoding="utf-8"))
            for name in CONFIG_SETTING_NAMES:
                if name in config and name not in settings_by_name:
                    settings_by_name[name] = {
                        "name": name, "value": config[name], "source": "freqtrade_config",
                    }
        except (OSError, ValueError, TypeError):
            pass

    methods = {node.name: node for node in class_node.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    indicators = _extract_indicators(methods["populate_indicators"]) if "populate_indicators" in methods else []
    entry_rules, exit_rules = [], []
    for name in ("populate_entry_trend", "populate_buy_trend"):
        if name in methods:
            entry_rules.extend(_extract_rules(methods[name]))
    for name in ("populate_exit_trend", "populate_sell_trend"):
        if name in methods:
            exit_rules.extend(_extract_rules(methods[name]))
    rules = {
        "status": "available", "strategy_name": class_node.name, "source_file": path.name,
        "settings": list(settings_by_name.values()), "parameters": parameters,
        "indicators": indicators, "entry_rules": entry_rules, "exit_rules": exit_rules,
        "limitations": [
            "Rules are parsed from archived source without executing it.",
            "Parameter values are declared source defaults unless Freqtrade recorded an override in the result artifact.",
            "Custom callbacks and dynamically generated conditions may require reading the source file.",
        ],
    }
    rules["narrative_sections"] = build_strategy_rules_narrative(rules)
    if include_code_review:
        rules["code_review"], rules["code_excerpts"] = _review_excerpts(tree, methods)
    return rules
