"""
AI Analysis Pydantic Models

Application-owned envelopes for AI-powered backtest analysis.
"""

from pydantic import BaseModel, ConfigDict, Field
from typing import Any, List, Optional, Literal
from datetime import datetime


class CitedStatement(BaseModel):
    """Advisory text whose material claims are traceable to deterministic facts."""

    text: str
    citations: List[str] = Field(min_length=1)


class StrategyStrength(BaseModel):
    """Individual strength or weakness item"""

    aspect: str = Field(
        description="What the strategy does well (for strengths) or poorly (for weaknesses)"
    )
    citations: List[str] = Field(min_length=1)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "aspect": "Strong risk-adjusted returns",
                "citations": ["result.sharpe"]
            }
        }
    )


class BacktestRecommendation(BaseModel):
    """Actionable recommendation for strategy improvement"""

    category: Literal["testing", "optimization", "risk", "feature", "deployment", "monitoring"] = Field(
        description="Type of recommendation"
    )
    action: str = Field(
        description="Specific action to take"
    )
    rationale: str = Field(
        description="Why this recommendation matters"
    )
    priority: Literal["critical", "high", "medium", "low"] = Field(
        description="Urgency level for this recommendation"
    )
    citations: List[str] = Field(min_length=1)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "category": "testing",
                "action": "Run additional Monte Carlo simulations with 10,000 iterations",
                "rationale": "Current 1,000 iterations may not capture tail risk adequately",
                "priority": "high",
                "citations": ["validation.monte_carlo"]
            }
        }
    )


class MetricAnalysis(BaseModel):
    """Deep-dive analysis of a specific metric"""

    metric_name: str = Field(
        description="Name of the metric being analyzed"
    )
    evidence_id: str = Field(description="Evidence fact that owns the metric value")
    interpretation: str = Field(
        description="What this metric means for the strategy"
    )
    red_flags: List[str] = Field(
        default_factory=list,
        description="Concerning aspects of this metric"
    )
    strengths: List[str] = Field(
        default_factory=list,
        description="Positive aspects of this metric"
    )
    citations: List[str] = Field(min_length=1)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "metric_name": "Sharpe Ratio",
                "evidence_id": "result.sharpe",
                "interpretation": "Excellent risk-adjusted returns, above industry benchmark of 1.5",
                "red_flags": [],
                "strengths": ["Consistently high returns", "Low volatility relative to profits"],
                "citations": ["result.sharpe"]
            }
        }
    )


class RobustnessInsights(BaseModel):
    """AI interpretation of robustness validation tests"""

    consistency_rating: Literal["excellent", "good", "fair", "poor"] = Field(
        description="Overall consistency assessment"
    )
    time_slicing_interpretation: str = Field(
        description="Analysis of time-slicing test results"
    )
    monte_carlo_interpretation: str = Field(
        description="Analysis of Monte Carlo simulation results"
    )
    rolling_returns_interpretation: str = Field(
        description="Analysis of rolling returns test results"
    )
    red_flags: List[str] = Field(
        default_factory=list,
        description="Concerns identified in robustness tests"
    )
    recommendations: List[str] = Field(
        default_factory=list,
        description="Specific actions to improve robustness"
    )
    citations: List[str] = Field(min_length=1)
    validation_schema_version: Optional[str] = Field(
        default=None,
        description="Validation contract used to produce this interpretation"
    )
    validation_method_version: Optional[str] = Field(
        default=None,
        description="Portfolio validation method used for this interpretation"
    )


class StrategyClassification(BaseModel):
    """Advisory AI description of the strategy's trading concept."""

    primary_family: Literal[
        "trend_following", "momentum", "mean_reversion", "breakout",
        "volatility", "grid_range", "statistical_relative_value",
        "hybrid_ensemble", "unclassified",
    ] = "unclassified"
    subfamily: Optional[str] = None
    secondary_attributes: List[str] = Field(default_factory=list)
    confidence_label: Literal["low", "medium", "high"] = "low"
    rationale: str = "No family classification was produced."
    citations: List[str] = Field(default_factory=lambda: ["result.strategy_name"])


class FullBacktestAnalysis(BaseModel):
    """Complete AI analysis of a backtest result"""

    model_config = ConfigDict(extra="forbid")

    # ===== Strategy Identification =====
    strategy_name: str = Field(
        description="Name of the trading strategy"
    )
    timeframe: str = Field(
        description="Timeframe used for backtesting (e.g., 1h, 4h, 1d)"
    )

    # ===== High-Level Summary =====
    evidence_stage: Literal["backtest_only"] = "backtest_only"
    overall_verdict: CitedStatement = Field(
        description="One-sentence summary of strategy quality"
    )
    risk_rating: Literal["unknown", "low", "medium", "high", "critical"] = Field(
        description="Risk level classification"
    )
    risk_rating_citations: List[str] = Field(min_length=1)
    tradability_assessment: CitedStatement = Field(
        description="Is this strategy ready for live trading? Why or why not?"
    )
    strategy_classification: StrategyClassification = Field(
        default_factory=StrategyClassification,
        description="Advisory family classification grounded in archived source and result evidence"
    )
    trading_activity_assessment: CitedStatement = Field(
        description="Assessment of cadence stability, bursts or dormancy, profitable and "
                    "loss-making busy periods, and observed OHLCV regimes. Clearly distinguish "
                    "measured market context from conditions inferred from strategy source."
    )

    # ===== Detailed Insights =====
    strengths: List[StrategyStrength] = Field(
        default_factory=list, max_length=5,
        description="Up to 5 citation-safe strengths of the strategy"
    )
    weaknesses: List[StrategyStrength] = Field(
        default_factory=list, max_length=5,
        description="Up to 5 citation-safe weaknesses or risks"
    )
    recommendations: List[BacktestRecommendation] = Field(
        default_factory=list, max_length=10,
        description="Up to 10 citation-safe prioritized recommendations"
    )

    # ===== Metric Deep-Dives =====
    key_metrics_analysis: List[MetricAnalysis] = Field(
        default_factory=list,
        description="Analysis of critical metrics (Sharpe, profit factor, etc.)"
    )

    # ===== Trading Implications =====
    optimal_market_conditions: CitedStatement = Field(
        description="Market conditions where this strategy performs best"
    )
    risk_factors: List[CitedStatement] = Field(
        default_factory=list,
        description="Key risk factors to monitor during live trading"
    )
    position_sizing_notes: CitedStatement = Field(
        description="Guidance on position sizing and risk management"
    )
    monitoring_requirements: CitedStatement = Field(
        description="What to monitor when running this strategy live"
    )

    # ===== Robustness (Optional) =====
    robustness_insights: Optional[RobustnessInsights] = Field(
        default=None,
        description="Robustness validation test interpretation (if available)"
    )

    # ===== Blog Post / Narrative Summary =====
    blog_post: CitedStatement = Field(
        description="A substantial 300-500 word evidence-cited strategy review in at least four "
                    "paragraphs. Explain actual settings and signal rules, performance, risk, trading "
                    "activity, robustness, limitations, and the verdict without presenting backtest "
                    "evidence as future performance."
    )

    # ===== Metadata =====
    model_used: str = Field(
        description="LLM model that generated this analysis"
    )
    provider: str = Field(
        description="AI provider (openrouter, anthropic, openai, local)"
    )
    tokens_used: int = Field(
        description="Total tokens consumed for this analysis"
    )
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: Optional[float] = Field(
        description="Provider-reported or catalog-derived cost; null when unknown"
    )
    generated_at: datetime = Field(
        default_factory=datetime.now,
        description="When this analysis was generated"
    )
    validation_schema_version: Optional[str] = Field(
        default=None,
        description="Validation contract associated with the cached analysis"
    )
    validation_method_version: Optional[str] = Field(
        default=None,
        description="Portfolio validation method associated with the cached analysis"
    )
    cache_provenance: Optional[dict[str, Any]] = Field(
        default=None,
        description="Result, artifact, model, prompt, and calculation identity used by the cache"
    )
    evidence_packet: Optional[dict[str, Any]] = Field(
        default=None, description="Deterministic facts shown separately from AI interpretation"
    )
    response_id: Optional[str] = None
    upstream_provider: Optional[str] = None
    analysis_warnings: List[str] = Field(
        default_factory=list,
        description="Application notices about provider fields that were safely omitted or replaced",
    )


class NarrativeBacktestAnalysis(BaseModel):
    """Stored metadata around a provider's free-form Markdown strategy review.

    The provider is not asked to produce this shape. StratScorer creates the envelope after
    accepting a non-empty narrative, which avoids coupling model output to a fragile JSON schema.
    """

    model_config = ConfigDict(extra="forbid")

    narrative: str = Field(min_length=1)
    response_format: Literal["markdown"] = "markdown"
    strategy_name: str
    timeframe: str
    evidence_stage: Literal["backtest_only"] = "backtest_only"
    model_used: str
    provider: str
    tokens_used: int
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: Optional[float] = None
    generated_at: datetime = Field(default_factory=datetime.now)
    validation_schema_version: Optional[str] = None
    validation_method_version: Optional[str] = None
    cache_provenance: Optional[dict[str, Any]] = None
    evidence_packet: Optional[dict[str, Any]] = None
    narrative_verification: Optional[dict[str, Any]] = Field(
        default=None,
        description="Local non-blocking checks; provider narrative is preserved unchanged",
    )
    response_id: Optional[str] = None
    upstream_provider: Optional[str] = None


class ComparisonResult(BaseModel):
    """Multi-strategy comparison and ranking"""

    strategies_analyzed: int = Field(
        description="Number of strategies compared"
    )
    ranking: List[str] = Field(
        description="Strategy names in order from best to worst"
    )
    scores: dict[str, float] = Field(
        description="Composite score (0-100) for each strategy"
    )
    winner_justification: str = Field(
        description="Why the top strategy wins"
    )
    runner_up_notes: str = Field(
        description="Analysis of close alternatives"
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Red flags across the group of strategies"
    )


class ConversationMessage(BaseModel):
    """Single message in a conversation"""

    role: Literal["user", "assistant", "system"] = Field(
        description="Who sent this message"
    )
    content: str = Field(
        description="Message content"
    )
    timestamp: datetime = Field(
        default_factory=datetime.now,
        description="When this message was sent"
    )


class UsageStats(BaseModel):
    """Daily usage statistics"""

    date: str = Field(
        description="Date (YYYY-MM-DD)"
    )
    analyses_count: int = Field(
        description="Number of analyses performed"
    )
    tokens_used: int = Field(
        description="Total tokens consumed"
    )
    cost_usd: float = Field(
        description="Total cost in USD"
    )
    anthropic_count: int = Field(
        default=0,
        description="Analyses using Anthropic"
    )
    openai_count: int = Field(
        default=0,
        description="Analyses using OpenAI"
    )
    local_count: int = Field(
        default=0,
        description="Analyses using local models"
    )
    cache_hits: int = Field(
        default=0,
        description="Number of cache hits"
    )
    cache_misses: int = Field(
        default=0,
        description="Number of cache misses"
    )
    cache_hit_rate_pct: Optional[float] = Field(
        default=None,
        description="Cache hit rate percentage"
    )


if __name__ == "__main__":
    # Test model serialization
    print("Testing Pydantic models...")

    # Test StrategyStrength
    strength = StrategyStrength(
        aspect="Excellent Sharpe ratio",
        confidence=0.95,
        evidence="Sharpe ratio of 2.3 exceeds benchmark of 1.5"
    )
    print(f"\n✅ StrategyStrength: {strength.model_dump_json(indent=2)}")

    # Test BacktestRecommendation
    rec = BacktestRecommendation(
        category="testing",
        action="Run forward testing on paper trading account",
        rationale="Backtest looks promising but needs real-world validation",
        priority="high"
    )
    print(f"\n✅ BacktestRecommendation: {rec.model_dump_json(indent=2)}")

    print("\n✅ All models validated successfully!")
