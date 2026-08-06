from pydantic import BaseModel, EmailStr, Field


class LeadPayload(BaseModel):
    """Inbound form submission. The webhook's public contract."""

    email: EmailStr
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(default="", max_length=100)
    company: str = Field(default="", max_length=200)
    website: str = Field(default="", max_length=300)
    message: str = Field(default="", max_length=5000)


class Enrichment(BaseModel):
    """Normalized output of any enrichment provider."""

    source: str  # prospeo | aiark | domain_scrape | none
    job_title: str = ""
    seniority: str = ""
    company_name: str = ""
    industry: str = ""
    employee_count: int | None = None   # midpoint estimate when only a band is known
    employee_range: str = ""            # e.g. "51-200" as reported by the vendor
    company_description: str = ""
    tech_keywords: list[str] = []
    city: str = ""
    state: str = ""
    country: str = ""
    founded_year: int | None = None
    linkedin_url: str = ""
    phone: str = ""
    person_city: str = ""
    person_state: str = ""
    person_country: str = ""
    person_linkedin: str = ""
    person_headline: str = ""
    role_start_date: str = ""        # YYYY-MM-DD
    months_in_role: int | None = None


class PipelineResult(BaseModel):
    status: str  # processed | dead_letter
    contact_id: str = ""
    company_id: str = ""
    contact_created: bool = False
    company_created: bool = False
    score: int = 0
    score_reasons: list[str] = []
    owner: str = ""
    enrichment_source: str = "none"
    error: str = ""
