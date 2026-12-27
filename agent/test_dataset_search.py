"""
TEST: DATA RESEARCH AND ANALYSIS AGENT
Online Dataset Discovery (agent/test_dataset_search.py)
"""

from agent.planner import TaskPlanner
from agent.tools.dataset_search import DatasetSearcher


def main() -> None:
    research_question = (
        "Analyze monthly inflation rate and food price trends "
        "in Nigeria from 2018 to 2025."
    )

    print("=" * 70)
    print("DATASET DISCOVERY ENGINE TEST")
    print("=" * 70)

    # Stage 1: Generate the research plan.
    planner = TaskPlanner()
    plan = planner.create_plan(research_question)

    print("\nResearch plan generated.")
    print(f"Original Question: {plan.research_question}")
    print(f"Has Local File:    {plan.has_local_file}")
    print(f"Granularity:       {plan.granularity} (Require Timestamp: {plan.require_timestamp})")
    print("Search Queries:")
    for q in plan.search_queries:
        print(f"  - {q}")

    # Stage 2: Discover candidate datasets.
    searcher = DatasetSearcher()
    candidates = searcher.discover(
        plan=plan,
        max_results_per_query=4,
    )

    print("\n" + "=" * 70)
    print(f"RANKED CANDIDATE DATASETS ({len(candidates)} VERIFIED RESULTS)")
    print("=" * 70)

    for idx, c in enumerate(candidates, start=1):
        print(f"\n#{idx} [{c.candidate_id}] Score: {c.relevance_score}/10 | Credibility: {c.credibility_tier.upper()}")
        print(f"   Title:       {c.title}")
        print(f"   Provider:    {c.provider} ({c.domain})")
        print(f"   Format:      {c.detected_format} ({c.access_type})")
        print(f"   Time Claim:  {c.time_dimension_claimed} (Granularity: {c.claimed_granularity} | Status: {c.temporal_verification_status})")
        print(f"   URL:         {c.url}")
        print(f"   Rationale:   {c.rationale}")


if __name__ == "__main__":
    main()