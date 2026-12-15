"""
Unit tests for the Strategy Performance Scoring System (V1)

Tests verify:
- Normalization calculations match specification
- Deal-breaker detection and rejection
- Component score aggregation
- Transform logic (Profit Factor logarithm)
- Sample size scoring (logarithmic)
- Grade assignment
- Config versioning and hashing
"""

import unittest
import math
from pathlib import Path
import sys

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from scoring import StrategyScorer


class TestNormalization(unittest.TestCase):
    """Test metric normalization using fixed anchors."""

    def setUp(self):
        """Load configuration for testing."""
        self.config = StrategyScorer.get_config()
        self.anchors = self.config['anchors']

    def test_sharpe_normalization(self):
        """Test Sharpe ratio normalization (higher is better)."""
        anchor = self.anchors['sharpe']

        # Test at lower anchor (-0.5)
        score = StrategyScorer.normalize_metric(-0.5, anchor)
        self.assertAlmostEqual(score, 0.0, places=2)

        # Test at upper anchor (3.0)
        score = StrategyScorer.normalize_metric(3.0, anchor)
        self.assertAlmostEqual(score, 100.0, places=2)

        # Test at midpoint (1.25)
        score = StrategyScorer.normalize_metric(1.25, anchor)
        self.assertAlmostEqual(score, 50.0, places=2)

        # Test clamping above upper
        score = StrategyScorer.normalize_metric(5.0, anchor)
        self.assertAlmostEqual(score, 100.0, places=2)

        # Test clamping below lower
        score = StrategyScorer.normalize_metric(-2.0, anchor)
        self.assertAlmostEqual(score, 0.0, places=2)

    def test_drawdown_normalization_inverse(self):
        """Test max drawdown normalization (lower is better, inverse)."""
        anchor = self.anchors['max_drawdown']

        # Test at lower anchor (0.05) - best
        score = StrategyScorer.normalize_metric(0.05, anchor)
        self.assertAlmostEqual(score, 100.0, places=2)

        # Test at upper anchor (0.50) - worst acceptable
        score = StrategyScorer.normalize_metric(0.50, anchor)
        self.assertAlmostEqual(score, 0.0, places=2)

        # Test at midpoint (0.275)
        score = StrategyScorer.normalize_metric(0.275, anchor)
        self.assertAlmostEqual(score, 50.0, places=2)

        # Test clamping - drawdown worse than 50%
        score = StrategyScorer.normalize_metric(0.60, anchor)
        self.assertAlmostEqual(score, 0.0, places=2)

    def test_profit_factor_ln_normalization(self):
        """Test profit factor (log-transformed) normalization."""
        anchor = self.anchors['profit_factor_ln']

        # PF = 1.0 → ln(1.0) = 0.0 (lower anchor)
        score = StrategyScorer.normalize_metric(0.0, anchor)
        self.assertAlmostEqual(score, 0.0, places=2)

        # PF = 2.5 → ln(2.5) ≈ 0.9163 (upper anchor)
        score = StrategyScorer.normalize_metric(0.9162907319, anchor)
        self.assertAlmostEqual(score, 100.0, places=2)

        # PF = 1.6 → ln(1.6) ≈ 0.47
        ln_1_6 = math.log(1.6)
        expected = (ln_1_6 / 0.9162907319) * 100
        score = StrategyScorer.normalize_metric(ln_1_6, anchor)
        self.assertAlmostEqual(score, expected, places=2)


class TestDealBreakers(unittest.TestCase):
    """Test deal-breaker threshold detection."""

    def test_insufficient_trades(self):
        """Test rejection for < 30 trades."""
        data = {
            'total_trades': 25,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20
        }

        result = StrategyScorer.calculate_score(data)

        self.assertEqual(result['total_score'], 0.0)
        self.assertEqual(result['grade'], 'F*')
        self.assertIsNotNone(result['deal_breakers'])
        self.assertTrue(any('Trades' in db for db in result['deal_breakers']))

    def test_unprofitable_strategy(self):
        """Test rejection for Profit Factor < 1.0."""
        data = {
            'total_trades': 100,
            'profit_factor': 0.85,
            'max_drawdown_account': 0.20
        }

        result = StrategyScorer.calculate_score(data)

        self.assertEqual(result['total_score'], 0.0)
        self.assertEqual(result['grade'], 'F*')
        self.assertIsNotNone(result['deal_breakers'])
        self.assertTrue(any('PF' in db for db in result['deal_breakers']))

    def test_excessive_drawdown(self):
        """Test rejection for Max Drawdown > 50%."""
        data = {
            'total_trades': 100,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.56
        }

        result = StrategyScorer.calculate_score(data)

        self.assertEqual(result['total_score'], 0.0)
        self.assertEqual(result['grade'], 'F*')
        self.assertIsNotNone(result['deal_breakers'])
        self.assertTrue(any('DD' in db for db in result['deal_breakers']))

    def test_multiple_deal_breakers(self):
        """Test rejection with multiple violations."""
        data = {
            'total_trades': 20,
            'profit_factor': 0.75,
            'max_drawdown_account': 0.60
        }

        result = StrategyScorer.calculate_score(data)

        self.assertEqual(result['total_score'], 0.0)
        self.assertEqual(result['grade'], 'F*')
        self.assertEqual(len(result['deal_breakers']), 3)


class TestTransforms(unittest.TestCase):
    """Test metric transformations."""

    def test_profit_factor_transform(self):
        """Test logarithmic transformation of Profit Factor."""
        data = {
            'total_trades': 100,
            'profit_factor': 2.0,
            'max_drawdown_account': 0.20,
            'sharpe': 1.0,
            'sortino': 1.2,
            'calmar': 0.8,
            'expectancy': 0.2,
            'cagr': 0.15,
            'sqn': 2.0,
            'winrate': 0.55
        }

        result = StrategyScorer.calculate_score(data)

        # Should not crash and should produce valid score
        self.assertGreater(result['total_score'], 0)
        self.assertIsNone(result['deal_breakers'])

    def test_profit_factor_zero_handling(self):
        """Test safety floor for zero/negative PF."""
        # Note: PF < 1.0 triggers deal-breaker, so this tests the safety mechanism
        data = {
            'total_trades': 100,
            'profit_factor': 0.0,  # Would trigger deal-breaker
            'max_drawdown_account': 0.20
        }

        result = StrategyScorer.calculate_score(data)

        # Should be rejected due to deal-breaker, not crash
        self.assertEqual(result['total_score'], 0.0)
        self.assertEqual(result['grade'], 'F*')


class TestSampleSizeScoring(unittest.TestCase):
    """Test logarithmic sample size scoring."""

    def test_minimum_trades(self):
        """Test score at minimum threshold (30 trades)."""
        data = {
            'total_trades': 30,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20,
            'sharpe': 1.0,
            'sortino': 1.2,
            'calmar': 0.8,
            'expectancy': 0.2,
            'cagr': 0.15,
            'sqn': 2.0,
            'winrate': 0.55
        }

        result = StrategyScorer.calculate_score(data)

        # Sample size score should be close to 0 at minimum
        self.assertAlmostEqual(result['components']['sample_size'], 0.0, places=1)

    def test_maximum_trades(self):
        """Test score at maximum threshold (300+ trades)."""
        data = {
            'total_trades': 350,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20,
            'sharpe': 1.0,
            'sortino': 1.2,
            'calmar': 0.8,
            'expectancy': 0.2,
            'cagr': 0.15,
            'sqn': 2.0,
            'winrate': 0.55
        }

        result = StrategyScorer.calculate_score(data)

        # Sample size score should be 100 at/above maximum
        self.assertAlmostEqual(result['components']['sample_size'], 100.0, places=1)

    def test_midpoint_trades(self):
        """Test logarithmic scaling at midpoint (~95 trades)."""
        data = {
            'total_trades': 95,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20,
            'sharpe': 1.0,
            'sortino': 1.2,
            'calmar': 0.8,
            'expectancy': 0.2,
            'cagr': 0.15,
            'sqn': 2.0,
            'winrate': 0.55
        }

        result = StrategyScorer.calculate_score(data)

        # Should be roughly 50 due to logarithmic scaling
        self.assertGreater(result['components']['sample_size'], 40.0)
        self.assertLess(result['components']['sample_size'], 60.0)


class TestComponentAggregation(unittest.TestCase):
    """Test component score aggregation."""

    def test_component_weights_sum_to_one(self):
        """Verify component weights sum to 1.0."""
        config = StrategyScorer.get_config()
        weights = config['weights']['components']

        total = sum(weights.values())
        self.assertAlmostEqual(total, 1.0, places=6)

    def test_subweights_sum_to_one(self):
        """Verify subweights within each component sum to 1.0."""
        config = StrategyScorer.get_config()
        subweights = config['weights']['subweights']

        for component, weights in subweights.items():
            total = sum(weights.values())
            self.assertAlmostEqual(total, 1.0, places=6,
                                 msg=f"{component} subweights don't sum to 1.0")

    def test_perfect_strategy_scores_high(self):
        """Test that an ideal strategy scores very high."""
        data = {
            'total_trades': 500,
            'profit_factor': 2.5,
            'max_drawdown_account': 0.05,
            'sharpe': 3.0,
            'sortino': 4.0,
            'calmar': 3.0,
            'expectancy': 0.5,
            'cagr': 0.75,
            'sqn': 5.0,
            'winrate': 0.70
        }

        result = StrategyScorer.calculate_score(data)

        # Should score very high (near 100)
        self.assertGreater(result['total_score'], 90.0)
        self.assertEqual(result['grade'], 'A+')

    def test_poor_strategy_scores_low(self):
        """Test that a poor strategy scores low."""
        data = {
            'total_trades': 50,
            'profit_factor': 1.1,
            'max_drawdown_account': 0.45,
            'sharpe': 0.0,
            'sortino': 0.1,
            'calmar': 0.05,
            'expectancy': 0.02,
            'cagr': 0.05,
            'sqn': 1.0,
            'winrate': 0.30
        }

        result = StrategyScorer.calculate_score(data)

        # Should score low
        self.assertLess(result['total_score'], 40.0)
        self.assertEqual(result['grade'], 'F')


class TestGradeAssignment(unittest.TestCase):
    """Test grade and recommendation assignment."""

    def test_grade_thresholds(self):
        """Test all grade threshold boundaries."""
        test_cases = [
            (95, 'A+', 'Exceptional'),
            (90, 'A+', 'Exceptional'),
            (87, 'A', 'Excellent'),
            (85, 'A', 'Excellent'),
            (82, 'A-', 'Excellent'),
            (77, 'B+', 'Very Good'),
            (72, 'B', 'Very Good'),
            (67, 'B-', 'Good'),
            (62, 'C+', 'Good'),
            (57, 'C', 'Average'),
            (52, 'C-', 'Average'),
            (47, 'D+', 'Below Average'),
            (42, 'D', 'Below Average'),
            (35, 'F', 'Poor'),
        ]

        for score, expected_grade, expected_rating in test_cases:
            grade_info = StrategyScorer.get_grade(score)
            self.assertEqual(grade_info['grade'], expected_grade,
                           f"Score {score} should be grade {expected_grade}")
            self.assertEqual(grade_info['label'], expected_rating)

    def test_recommendations_exist(self):
        """Verify all grades have recommendations."""
        for score in range(0, 101, 5):
            grade_info = StrategyScorer.get_grade(score)
            self.assertIn('recommendation', grade_info)
            self.assertIsInstance(grade_info['recommendation'], str)
            self.assertGreater(len(grade_info['recommendation']), 0)


class TestVersioning(unittest.TestCase):
    """Test configuration versioning and hashing."""

    def test_version_in_config(self):
        """Verify version is specified in config."""
        config = StrategyScorer.get_config()
        self.assertIn('version', config)
        self.assertEqual(config['version'], 'v1.0')

    def test_config_hash_deterministic(self):
        """Verify config hash is deterministic."""
        hash1 = StrategyScorer._config_hash

        # Reset class state
        StrategyScorer._config = None
        StrategyScorer._config_hash = None

        # Reload
        StrategyScorer.get_config()
        hash2 = StrategyScorer._config_hash

        self.assertEqual(hash1, hash2, "Config hash should be deterministic")

    def test_score_includes_version(self):
        """Verify scoring results include version metadata."""
        data = {
            'total_trades': 100,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20,
            'sharpe': 1.0,
            'sortino': 1.2,
            'calmar': 0.8,
            'expectancy': 0.2,
            'cagr': 0.15,
            'sqn': 2.0,
            'winrate': 0.55
        }

        result = StrategyScorer.calculate_score(data)

        self.assertIn('scoring_version', result)
        self.assertIn('config_hash', result)
        self.assertEqual(result['scoring_version'], 'v1.0')
        self.assertIsInstance(result['config_hash'], str)
        self.assertEqual(len(result['config_hash']), 8)


class TestEdgeCases(unittest.TestCase):
    """Test edge cases and error handling."""

    def test_missing_metrics(self):
        """Test handling of missing/None metrics."""
        data = {
            'total_trades': 100,
            'profit_factor': 1.5,
            'max_drawdown_account': 0.20,
            # Most metrics missing
        }

        result = StrategyScorer.calculate_score(data)

        # Should not crash, should produce a score
        self.assertIsInstance(result['total_score'], (int, float))
        self.assertIn('grade', result)

    def test_extreme_values(self):
        """Test extreme but valid metric values."""
        data = {
            'total_trades': 10000,
            'profit_factor': 10.0,
            'max_drawdown_account': 0.01,
            'sharpe': 10.0,
            'sortino': 15.0,
            'calmar': 20.0,
            'expectancy': 2.0,
            'cagr': 5.0,
            'sqn': 20.0,
            'winrate': 0.95
        }

        result = StrategyScorer.calculate_score(data)

        # Should clamp to 100
        self.assertLessEqual(result['total_score'], 100.0)
        self.assertEqual(result['grade'], 'A+')

    def test_batch_scoring(self):
        """Test batch scoring of multiple strategies."""
        strategies = [
            {
                'strategy_name': 'Strategy1',
                'total_trades': 100,
                'profit_factor': 1.5,
                'max_drawdown_account': 0.20,
                'sharpe': 1.0,
                'sortino': 1.2,
                'calmar': 0.8,
                'expectancy': 0.2,
                'cagr': 0.15,
                'sqn': 2.0,
                'winrate': 0.55
            },
            {
                'strategy_name': 'Strategy2',
                'total_trades': 200,
                'profit_factor': 2.0,
                'max_drawdown_account': 0.15,
                'sharpe': 2.0,
                'sortino': 2.5,
                'calmar': 1.5,
                'expectancy': 0.3,
                'cagr': 0.25,
                'sqn': 3.0,
                'winrate': 0.60
            }
        ]

        ranked = StrategyScorer.batch_score_strategies(strategies)

        self.assertEqual(len(ranked), 2)
        # Strategy2 should rank higher
        self.assertEqual(ranked[0]['strategy_name'], 'Strategy2')
        self.assertEqual(ranked[1]['strategy_name'], 'Strategy1')
        self.assertGreater(ranked[0]['total_score'], ranked[1]['total_score'])


class TestCalculationAccuracy(unittest.TestCase):
    """Test calculation accuracy against known examples."""

    def test_specification_example(self):
        """Test against the example from the specification document."""
        # Example from Strategy_Performance_Scoring_Specification.md
        data = {
            'total_trades': 150,
            'winrate': 0.55,
            'profit_factor': 1.75,
            'sharpe': 1.8,
            'sortino': 2.1,
            'calmar': 1.5,
            'expectancy': 0.35,
            'cagr': 0.25,
            'sqn': 2.3,
            'max_drawdown_account': 0.18,
        }

        result = StrategyScorer.calculate_score(data)

        # Verify it's in expected range (mid-B range based on metrics)
        self.assertGreater(result['total_score'], 50.0)
        self.assertLess(result['total_score'], 75.0)
        self.assertIsNone(result['deal_breakers'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
