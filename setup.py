from setuptools import find_packages, setup

setup(
    name="ai-job-shortlist-agent",
    version="2.0.0",
    description="Personal AI Job Search and Shortlisting Agent",
    packages=find_packages(),
    python_requires=">=3.10",
    entry_points={
        "console_scripts": [
            "job-agent=app.cli:main",
        ],
    },
)
