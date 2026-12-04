"""Facts about a lead that validators, prompts and storage all need."""

# ---------------- career categories (the bot offers exactly these) ----------------
CAREER_CATEGORIES: dict[str, str] = {
    "software_engineering": "Software Engineering",
    "data_science_ai": "Data Science and AI",
    "product_management": "Product Management",
    "ui_ux_design": "UI UX Design",
    "digital_marketing": "Digital Marketing",
    "sales_business_development": "Sales and Business Development",
    "finance_accounting": "Finance and Accounting",
    "human_resources": "Human Resources",
}

# ---------------- limits ----------------
MIN_AGE = 18
MAX_AGE = 65
MIN_WORKING_AGE = 16  # experience can't start before this age
MAX_EXPERIENCE = 50
