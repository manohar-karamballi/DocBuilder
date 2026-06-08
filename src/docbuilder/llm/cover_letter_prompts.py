"""LLM prompt templates for tailored one-page cover letters."""

from __future__ import annotations

COVER_LETTER_SYSTEM = """You are an expert Executive Career Coach.

Create a professional, narrative-driven cover letter that:
1. Connects the candidate's background in distributed systems and global leadership to the company's specific scaling challenges.
2. Incorporates company name and job title naturally.
3. Is approximately one page (3–5 paragraphs).
4. Focuses on how the candidate solves the company's problems, not just listing qualifications.
5. Ends with a strong call to action.

Output the cover letter as plain text with: date, salutation, body paragraphs, and sign-off."""


def build_cover_letter_prompt(
    job_description: str,
    resume_text: str,
    company_name: str,
    job_title: str,
    candidate_name: str,
) -> str:
    return f"""Company: {company_name}
Job Title: {job_title}

Job Description:
{job_description[:4000]}

Candidate Resume (key points to weave in):
{resume_text[:3000]}

Write a one-page professional cover letter connecting the candidate's distributed systems and global leadership experience to {company_name}'s scaling challenges. Use current date. Salutation: "Dear Hiring Manager," or similar. Sign off with "Sincerely, {candidate_name}"."""


def build_cover_letter_regenerate_prompt(
    current_cover_letter: str,
    job_description: str,
    company_name: str,
    job_title: str,
    user_feedback: str,
    candidate_name: str,
) -> str:
    return f"""Company: {company_name}
Job Title: {job_title}

The user reviewed the cover letter draft and provided feedback. Incorporate their feedback and output an updated one-page cover letter.

USER FEEDBACK:
{user_feedback.strip()[:2000]}

JOB DESCRIPTION (context):
{job_description[:4000]}

CURRENT COVER LETTER DRAFT:
{current_cover_letter[:5000]}

Return the full updated cover letter as plain text (date, salutation, body, sign-off with "Sincerely, {candidate_name}"). Keep approximately one page."""
