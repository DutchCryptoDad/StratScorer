"""
Strategy Performance Scoring System (V1)

This module implements a fixed-anchor composite scoring algorithm for ranking
trading strategies based on their backtest performance. The algorithm produces
a 0-100 score with letter grades (A+ to F) and actionable recommendations.

Methodology Overview:
--------------------
- Fixed-Anchor Composite Score (MCDA-style, NOT classical TOPSIS)
- Weighted scoring with industry-standard metric importance
- Normalized to 0-100 scale using predefined anchors
- Deal-breaker thresholds for automatic rejection
- Logarithmic transformations for statistical accuracy
- Versioned configuration for long-term stability

Core Components (Weighted):
--------------------------
1. Risk-Adjusted Returns (35%): Sharpe, Sortino, Calmar
2. Profitability (25%): Profit Factor (log), Expectancy (R-multiples), CAGR
3. Consistency (20%): SQN, Win Rate
4. Risk Management (15%): Max Drawdown (inverse)
5. Sample Size (5%): Logarithmic trade count scaling

Deal-Breakers (Automatic Rejection):
-----------------------------------
- Total Trades < 30 (insufficient statistical significance)
- Profit Factor < 1.0 (losing strategy)
- Max Drawdown > 50% (unacceptable risk of ruin)

Expectancy Metric Requirement:
-----------------------------
CRITICAL: This system expects 'expectancy' to be measured in R-multiples, where:
- R = initial risk per trade (e.g., distance to stop × position size)
- Expectancy_R = E[profit/loss in R-multiples per trade]
- Example: expectancy_r = 0.25 means "on average, gain 0.25R per trade"

R-multiples normalize for position sizing, making strategies comparable regardless
of capital allocation. If your backtester outputs expectancy as account percentage
or currency, you must convert it to R-multiples before scoring.

Freqtrade Note (VERIFIED): Freqtrade's 'expectancy' metric is ACCOUNT-BASED, not
R-multiple based. The formula used is: expectancy = (winrate × avg_win) - (loserate × avg_loss)
where avg_win and avg_loss are in absolute currency/percentage terms. This means:
- Scores ARE comparable across strategies with similar position sizing
- Scores may NOT be directly comparable across strategies with different position sizing
- For true position-size-normalized comparison, implement R-multiple conversion from
  individual trade data using stop-loss distances and actual risk per trade

Configuration Versioning:
------------------------
- Version: v1.0 (immutable once deployed)
- Config Hash: SHA256 hash of scoring_config_v1.json (first 8 chars)
- Purpose: Ensures score reproducibility and detects config changes
- V2 Path: Recalibrate anchors using percentile-based approach on real data

Version Control Rules:
- Any change to anchors, weights, transforms, or deal-breakers = new version
- Never modify v1.0 config after deployment
- Create scoring_config_v2.json for improvements
- Use recalculate_scores.py to update all strategies with new version

Output Schema:
-------------
{
    'total_score': float (0-100),
    'grade': str (A+, A, A-, B+, B, B-, C+, C, C-, D+, D, F, F*),
    'rating': str (Exceptional, Excellent, Good, Average, Poor, Rejected),
    'recommendation': str (actionable trading recommendation),
    'components': {
        'risk_adjusted_returns': float (0-100),
        'profitability': float (0-100),
        'consistency': float (0-100),
        'risk_management': float (0-100),
        'sample_size': float (0-100)
    },
    'deal_breakers': [str] or None,
    'scoring_version': str (e.g., "v1.0"),
    'config_hash': str (8-char hash)
}

References:
----------
- Strategy_Performance_Scoring_Specification.md (complete technical documentation)
- SCORE-SPEC-V1 (document ID for this implementation)
- Academic references in specification document

Usage:
------
from scoring import StrategyScorer

# Score a single strategy
result = StrategyScorer.calculate_score(backtest_data)
print(f"Score: {result['total_score']}/100, Grade: {result['grade']}")

# Batch scoring with ranking
ranked = StrategyScorer.batch_score_strategies([strat1, strat2, strat3])
for r in ranked:
    print(f"{r['rank']}. {r['strategy_name']}: {r['total_score']}")

Testing:
-------
Run unit tests with: python tests/test_scoring.py
Tests cover normalization, deal-breakers, transforms, aggregation, and versioning.
"""

import math
import json
import hashlib
from pathlib import Path

# Load Configuration
CONFIG_PATH = Path(__file__).parent / "scoring_config_v1.json"

def load_config():
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"Scoring config not found at {CONFIG_PATH}")
    with open(CONFIG_PATH, "r") as f:
        config = json.load(f)
    return config

def get_config_hash(config):
    """
    Compute a deterministic hash of the scoring configuration.

    The hash is used to:
    1. Detect configuration changes between scoring runs
    2. Track which exact config version was used for each score
    3. Enable score invalidation when config changes

    Implementation:
    - Serializes config dict to JSON with sorted keys (deterministic ordering)
    - Computes SHA256 hash of the JSON string
    - Returns first 8 characters for brevity (collision risk negligible)

    Args:
        config: Scoring configuration dict (anchors, weights, deal-breakers, etc.)

    Returns:
        str: 8-character hexadecimal hash (e.g., "f3990ced")

    Note:
        Same config always produces same hash. Any change to anchors, weights,
        transforms, or thresholds will change the hash, signaling that scores
        computed with different configs are not directly comparable.
    """
    config_str = json.dumps(config, sort_keys=True)
    return hashlib.sha256(config_str.encode("utf-8")).hexdigest()[:8]

class StrategyScorer:
    """
    Multi-criteria decision analysis scoring system for trading strategies.
    Implements SCORE-SPEC-V1.
    """
    
    _config = None
    _config_hash = None
    
    @classmethod
    def get_config(cls):
        if cls._config is None:
            cls._config = load_config()
            cls._config_hash = get_config_hash(cls._config)
        return cls._config

    @staticmethod
    def normalize_metric(value, anchor_config):
        """
        Normalize a metric to 0-100 scale using fixed anchors.
        
        Args:
            value: Raw metric value (after transform if applicable)
            anchor_config: Dict with 'L' (Lower), 'U' (Upper), 'inverse' keys
            
        Returns:
            Normalized score between 0.0 and 100.0
        """
        if value is None:
            value = 0.0 # Default fallback
            
        L = anchor_config['L']
        U = anchor_config['U']
        
        if U == L:
            return 50.0 # Degenerate case
        
        # Clamp value first? No, the Spec says:
        # score = 100 * clip((x - L) / (U - L), 0, 1)
        # So we compute normalized value then clamp.
        
        if anchor_config.get('inverse', False):
            # Lower is better (e.g. drawdown)
            z = (U - value) / (U - L)
        else:
            # Higher is better
            z = (value - L) / (U - L)
            
        z = max(0.0, min(1.0, z))
        return 100.0 * z

    @staticmethod
    def calculate_score(backtest_data):
        """
        Calculate comprehensive performance score (0-100) based on V1 Spec.

        Args:
            backtest_data: Dictionary containing backtest metrics

        Returns:
            Dictionary with score, grade, and component scores
        """
        config = StrategyScorer.get_config()
        
        # Helper to get metric safely
        def _get(key, default=None):
            val = backtest_data.get(key)
            return val if val is not None else default

        # 1. Extract Metrics
        total_trades = _get('total_trades', 0)
        profit_factor = _get('profit_factor', 0.0)
        max_dd = _get('max_drawdown_account', 1.0) # Default to 100% DD if missing
        
        # 2. Check Deal-Breakers
        deal_breakers = []
        db_config = config['deal_breakers']
        
        if total_trades < db_config['min_total_trades']:
             deal_breakers.append(f"Trades {total_trades} < {db_config['min_total_trades']}")
        
        if profit_factor < db_config['min_profit_factor']:
             deal_breakers.append(f"PF {profit_factor:.2f} < {db_config['min_profit_factor']}")
             
        if max_dd > db_config['max_drawdown']:
             deal_breakers.append(f"DD {max_dd:.2%} > {db_config['max_drawdown']:.0%}")
             
        if deal_breakers:
             return {
                'total_score': 0.0,
                'grade': config['grades']['deal_breaker_grade'],
                'rating': 'Rejected (deal-breaker)',
                'deal_breakers': deal_breakers,
                'components': {},
                'recommendation': 'DO NOT TRADE - Deal-breaker conditions detected',
                'scoring_version': config['version'],
                'config_hash': StrategyScorer._config_hash
             }

        # 3. Apply Transforms
        # Profit Factor -> ln(PF)
        pf_ln = math.log(profit_factor) if profit_factor > 0 else -10.0 # Safety floor
        
        # 4. Normalize Metrics
        anchors = config['anchors']
        
        # Risk Adjusted
        s_sharpe = StrategyScorer.normalize_metric(_get('sharpe', -10), anchors['sharpe'])
        s_sortino = StrategyScorer.normalize_metric(_get('sortino', -10), anchors['sortino'])
        s_calmar = StrategyScorer.normalize_metric(_get('calmar', -10), anchors['calmar'])
        
        # Profitability
        s_pf = StrategyScorer.normalize_metric(pf_ln, anchors['profit_factor_ln'])
        # Map 'expectancy' to 'expectancy_r' as per implementation plan
        s_exp = StrategyScorer.normalize_metric(_get('expectancy', -10), anchors['expectancy_r'])
        s_cagr = StrategyScorer.normalize_metric(_get('cagr', -10), anchors['cagr'])
        
        # Consistency
        s_sqn = StrategyScorer.normalize_metric(_get('sqn', -10), anchors['sqn'])
        s_wr = StrategyScorer.normalize_metric(_get('winrate', 0.0), anchors['win_rate'])
        
        # Risk Management
        s_dd = StrategyScorer.normalize_metric(max_dd, anchors['max_drawdown'])
        
        # Sample Size (Log Scale)
        n_cfg = anchors['total_trades']
        if total_trades < n_cfg['min']:
            s_n = 0.0
        elif total_trades >= n_cfg['max']:
            s_n = 100.0
        else:
             # (log(n) - log(min)) / (log(max) - log(min)) * 100
             log_n = math.log(total_trades)
             log_min = math.log(n_cfg['min'])
             log_max = math.log(n_cfg['max'])
             s_n = ((log_n - log_min) / (log_max - log_min)) * 100.0
             
        # 5. Component Aggregation
        w_comps = config['weights']['components']
        w_sub = config['weights']['subweights']
        
        # Risk Adjusted Returns
        comp_risk = (
            s_sharpe * w_sub['risk_adjusted_returns']['sharpe'] +
            s_sortino * w_sub['risk_adjusted_returns']['sortino'] +
            s_calmar * w_sub['risk_adjusted_returns']['calmar']
        )
        
        # Profitability
        comp_prof = (
            s_pf * w_sub['profitability']['profit_factor_ln'] +
            s_exp * w_sub['profitability']['expectancy_r'] +
            s_cagr * w_sub['profitability']['cagr']
        )
        
        # Consistency
        # Note: Spec defines SQN (0.45) and Win Rate (0.55)
        comp_cons = (
            s_sqn * w_sub['consistency']['sqn'] +
            s_wr * w_sub['consistency']['win_rate']
        )
        
        # Risk Management
        comp_rm = (
            s_dd * w_sub['risk_management']['max_drawdown']
        )
        
        # Sample Size
        comp_samp = s_n
        
        # 6. Total Score
        total_score = (
            comp_risk * w_comps['risk_adjusted_returns'] +
            comp_prof * w_comps['profitability'] +
            comp_cons * w_comps['consistency'] +
            comp_rm * w_comps['risk_management'] +
            comp_samp * w_comps['sample_size']
        )
        
        # 7. Determine Grade
        grade_info = StrategyScorer.get_grade(total_score)
        
        return {
            'total_score': round(total_score, 2),
            'grade': grade_info['grade'],
            'rating': grade_info['label'],
            'recommendation': grade_info['recommendation'],
            'components': {
                'risk_adjusted_returns': round(comp_risk, 2),
                'profitability': round(comp_prof, 2),
                'consistency': round(comp_cons, 2),
                'risk_management': round(comp_rm, 2),
                'sample_size': round(comp_samp, 2)
            },
            'deal_breakers': None,
            'scoring_version': config['version'],
            'config_hash': StrategyScorer._config_hash
        }

    @staticmethod
    def get_grade(score):
        """Convert numeric score to letter grade, rating, and recommendation."""
        config = StrategyScorer.get_config()
        # Thresholds are ordered descending
        for item in config['grades']['thresholds']:
            if score >= item['min_score']:
                return item
        # Fallback (should be covered by 0 min_score)
        return config['grades']['thresholds'][-1]

    @staticmethod
    def batch_score_strategies(strategies):
        """
        Score multiple strategies and return ranked list.

        Args:
            strategies: List of dicts containing backtest data

        Returns:
            List of strategies with scores, sorted by total_score descending
        """
        scored = []
        for strat in strategies:
            score_result = StrategyScorer.calculate_score(strat)
            strat['score_data'] = score_result
            strat['total_score'] = score_result['total_score']
            strat['grade'] = score_result['grade']
            strat['rating'] = score_result['rating']
            strat['scoring_version'] = score_result.get('scoring_version')
            scored.append(strat)

        # Sort by score descending
        scored.sort(key=lambda x: x['total_score'], reverse=True)

        # Add rank
        for i, strat in enumerate(scored, 1):
            strat['rank'] = i

        return scored


if __name__ == '__main__':
    # Test with sample data
    sample_strategy = {
        'strategy_name': 'TestStrategy',
        'total_trades': 150,
        'winrate': 0.55,
        'profit_factor': 1.75,
        'sharpe': 1.8,
        'sortino': 2.1,
        'calmar': 1.5,
        'expectancy': 0.35, # Assumed R-multiple
        'expectancy_ratio': 0.40,
        'cagr': 0.25,
        'sqn': 2.3,
        'max_drawdown_account': 0.18,
        'trailing_stop': True
    }

    result = StrategyScorer.calculate_score(sample_strategy)
    print(f"Strategy: {sample_strategy['strategy_name']}")
    print(f"Total Score: {result['total_score']}/100")
    print(f"Grade: {result['grade']} - {result['rating']}")
    print(f"Recommendation: {result['recommendation']}")
    print(f"Version: {result['scoring_version']} (Hash: {result['config_hash']})")
    
    if result.get('deal_breakers'):
        print(f"Deal Breakers: {result['deal_breakers']}")
    else:
        print("\nComponent Scores:")
        for component, score in result['components'].items():
            print(f"  {component}: {score}/100")
