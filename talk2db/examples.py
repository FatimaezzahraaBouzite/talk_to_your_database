"""Few-shot examples: question/SQL pairs written for the sample insurance database.

For each new question, the most similar examples (by word overlap) are put in
the prompt. These are deliberately different from the evaluation questions in
eval/questions.jsonl, so the accuracy score is not inflated by leakage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Example:
    question: str
    sql: str


EXAMPLES: list[Example] = [
    Example("How many agents work in Alberta?",
            "SELECT COUNT(*) AS agents FROM agents WHERE province = 'AB';"),
    Example("List the 5 most expensive Home policies with the customer's name.",
            "SELECT p.policy_id, c.first_name, c.last_name, p.annual_premium\n"
            "FROM policies p JOIN customers c ON c.customer_id = p.customer_id\n"
            "WHERE p.product = 'Home'\nORDER BY p.annual_premium DESC\nLIMIT 5;"),
    Example("What is the average claim amount paid for hail claims that were closed?",
            "SELECT ROUND(AVG(amount_paid), 2) AS avg_paid FROM claims\n"
            "WHERE peril = 'Hail' AND status = 'closed';"),
    Example("How many policies started in each year?",
            "SELECT strftime('%Y', start_date) AS year, COUNT(*) AS policies\n"
            "FROM policies GROUP BY year ORDER BY year;"),
    Example("Which cities in Ontario have the most customers?",
            "SELECT city, COUNT(*) AS customers FROM customers\n"
            "WHERE province = 'ON' GROUP BY city ORDER BY customers DESC;"),
    Example("What share of Tenant claims were denied?",
            "SELECT ROUND(100.0 * SUM(cl.status = 'denied') / COUNT(*), 1) AS pct_denied\n"
            "FROM claims cl JOIN policies p ON p.policy_id = cl.policy_id\n"
            "WHERE p.product = 'Tenant';"),
    Example("Which agent manages the most active policies?",
            "SELECT a.name, COUNT(*) AS active_policies\n"
            "FROM policies p JOIN agents a ON a.agent_id = p.agent_id\n"
            "WHERE p.status = 'active'\nGROUP BY a.agent_id, a.name\n"
            "ORDER BY active_policies DESC\nLIMIT 1;"),
    Example("Show monthly claim counts for 2024.",
            "SELECT strftime('%Y-%m', claim_date) AS month, COUNT(*) AS claims\n"
            "FROM claims WHERE claim_date BETWEEN '2024-01-01' AND '2024-12-31'\n"
            "GROUP BY month ORDER BY month;"),
    Example("How many insured vehicles are older than 2012?",
            "SELECT COUNT(*) AS vehicles FROM vehicles WHERE year < 2012;"),
    Example("Customers with more than one policy: how many are there?",
            "WITH multi AS (\n  SELECT customer_id FROM policies\n  GROUP BY customer_id HAVING COUNT(*) > 1\n)\n"
            "SELECT COUNT(*) AS customers FROM multi;"),
    Example("Rank provinces by total premium, with each province's share of the total.",
            "SELECT c.province, ROUND(SUM(p.annual_premium), 2) AS total_premium,\n"
            "       ROUND(100.0 * SUM(p.annual_premium) / SUM(SUM(p.annual_premium)) OVER (), 1) AS pct\n"
            "FROM policies p JOIN customers c ON c.customer_id = p.customer_id\n"
            "GROUP BY c.province ORDER BY total_premium DESC;"),
    Example("Which Tesla owners filed a claim?",
            "SELECT DISTINCT c.customer_id, c.first_name, c.last_name\n"
            "FROM vehicles v\nJOIN policies p ON p.policy_id = v.policy_id\n"
            "JOIN customers c ON c.customer_id = p.customer_id\n"
            "JOIN claims cl ON cl.policy_id = p.policy_id\nWHERE v.make = 'Tesla';"),
]

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "in", "for", "and", "to", "is", "are", "how", "what", "which",
         "with", "by", "each", "show", "me", "list", "many", "that", "were", "was", "do", "does"}


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def select_examples(question: str, k: int = 3, pool: list[Example] | None = None) -> list[Example]:
    """Return the k examples whose questions share the most words with `question`."""
    pool = EXAMPLES if pool is None else pool
    q = _tokens(question)

    def score(ex: Example) -> float:
        e = _tokens(ex.question) | _tokens(ex.sql)
        return len(q & e) / (len(q | e) or 1)

    return sorted(pool, key=score, reverse=True)[:k]
