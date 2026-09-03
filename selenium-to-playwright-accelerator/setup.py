from setuptools import setup, find_packages

setup(
    name="selenium-to-playwright-accelerator",
    version="0.1.0",
    packages=find_packages(where=".", include=["agents*", "core*", "orchestration*", "services*", "utils*", "tests*"]),
    package_dir={"": "."},
    python_requires=">=3.8",
    install_requires=[
        "playwright>=1.40.0",
        "selenium>=4.15.0",
        "pytest>=7.4.0",
        "toml>=0.10.2",
    ],
    entry_points={
        "console_scripts": [
            "qe-accelerator=cli:main",
        ],
    },
)