from __future__ import annotations

from collections import OrderedDict

# Comprehensive curated dictionary mapping canonical skills to explicit valid aliases.
# Semantic approximations (e.g. "REST API" -> "Java" or "cloud" -> "AWS") are strictly prohibited.
CURATED_SKILL_ALIASES: OrderedDict[str, list[str]] = OrderedDict([
    # Languages
    ("python", ["python", "python3", "py"]),
    ("java", ["java", "core java", "java 8", "java 11", "java 17", "java 21"]),
    ("javascript", ["javascript", "js", "ecmascript"]),
    ("typescript", ["typescript", "ts"]),
    ("golang", ["golang", "go language", "go lang"]),
    ("rust", ["rust", "rustlang"]),
    ("c++", ["c++", "cpp"]),
    ("c#", ["c#", "c sharp", "csharp"]),
    ("ruby", ["ruby"]),
    ("php", ["php"]),
    ("scala", ["scala"]),
    ("kotlin", ["kotlin"]),
    ("swift", ["swift"]),
    ("r", ["r language", "r-lang"]),

    # Backend Frameworks
    ("spring boot", ["spring boot", "springboot", "spring-boot"]),
    ("spring", ["spring framework", "spring mvc", "spring core"]),
    ("fastapi", ["fastapi", "fast-api"]),
    ("django", ["django", "django rest framework", "drf"]),
    ("flask", ["flask"]),
    ("express.js", ["express", "express.js", "expressjs"]),
    ("nest.js", ["nestjs", "nest.js"]),
    ("node.js", ["node.js", "nodejs", "node js", "node"]),
    (".net", [".net", "dotnet", "asp.net", ".net core", "asp.net core"]),
    ("ruby on rails", ["ruby on rails", "rails"]),

    # Frontend Frameworks & Libraries
    ("react", ["react", "react.js", "reactjs"]),
    ("angular", ["angular", "angular.js", "angularjs", "angular 2+"]),
    ("vue.js", ["vue", "vue.js", "vuejs"]),
    ("next.js", ["next.js", "nextjs"]),
    ("svelte", ["svelte"]),
    ("html", ["html", "html5"]),
    ("css", ["css", "css3", "sass", "scss"]),
    ("tailwind css", ["tailwind", "tailwindcss", "tailwind css"]),

    # Cloud Platforms
    ("aws", ["aws", "amazon web services"]),
    ("azure", ["azure", "microsoft azure"]),
    ("gcp", ["gcp", "google cloud", "google cloud platform"]),

    # Databases & Storage
    ("sql", ["sql"]),
    ("postgresql", ["postgresql", "postgres", "psql"]),
    ("mysql", ["mysql"]),
    ("mongodb", ["mongodb", "mongo db", "mongo"]),
    ("redis", ["redis"]),
    ("elasticsearch", ["elasticsearch", "elastic search"]),
    ("dynamodb", ["dynamodb", "dynamo db"]),
    ("cassandra", ["cassandra", "apache cassandra"]),
    ("oracle", ["oracle database", "oracle db", "oracle sql"]),
    ("snowflake", ["snowflake"]),
    ("bigquery", ["bigquery", "google bigquery"]),

    # Messaging & Distributed Systems
    ("kafka", ["kafka", "apache kafka"]),
    ("rabbitmq", ["rabbitmq", "rabbit mq"]),
    ("grpc", ["grpc"]),
    ("graphql", ["graphql"]),

    # DevOps, Containers & Infrastructure
    ("docker", ["docker"]),
    ("kubernetes", ["kubernetes", "k8s"]),
    ("terraform", ["terraform"]),
    ("ansible", ["ansible"]),
    ("jenkins", ["jenkins"]),
    ("github actions", ["github actions"]),
    ("gitlab ci", ["gitlab ci", "gitlab-ci"]),
    ("linux", ["linux", "unix"]),
    ("git", ["git", "github", "gitlab"]),

    # Big Data & AI/ML
    ("spark", ["apache spark", "spark", "pyspark"]),
    ("hadoop", ["hadoop", "apache hadoop"]),
    ("pandas", ["pandas"]),
    ("numpy", ["numpy"]),
    ("scikit-learn", ["scikit-learn", "sklearn"]),
    ("pytorch", ["pytorch", "torch"]),
    ("tensorflow", ["tensorflow", "tf"]),
    ("langchain", ["langchain"]),
])

SKILL_CATEGORIES_MAP: dict[str, str] = {
    # Languages
    "python": "Languages", "java": "Languages", "javascript": "Languages", "typescript": "Languages",
    "golang": "Languages", "rust": "Languages", "c++": "Languages", "c#": "Languages", "ruby": "Languages",
    "php": "Languages", "scala": "Languages", "kotlin": "Languages", "swift": "Languages", "r": "Languages",
    
    # Frameworks
    "spring boot": "Frameworks", "spring": "Frameworks", "fastapi": "Frameworks", "django": "Frameworks",
    "flask": "Frameworks", "express.js": "Frameworks", "nest.js": "Frameworks", "node.js": "Frameworks",
    ".net": "Frameworks", "ruby on rails": "Frameworks", "react": "Frameworks", "angular": "Frameworks",
    "vue.js": "Frameworks", "next.js": "Frameworks", "svelte": "Frameworks", "tailwind css": "Frameworks",
    
    # Cloud
    "aws": "Cloud", "azure": "Cloud", "gcp": "Cloud",
    
    # Databases
    "sql": "Databases", "postgresql": "Databases", "mysql": "Databases", "mongodb": "Databases",
    "redis": "Databases", "elasticsearch": "Databases", "dynamodb": "Databases", "cassandra": "Databases",
    "oracle": "Databases", "snowflake": "Databases", "bigquery": "Databases",
    
    # Tools & DevOps
    "docker": "Tools", "kubernetes": "Tools", "terraform": "Tools", "ansible": "Tools", "jenkins": "Tools",
    "github actions": "Tools", "gitlab ci": "Tools", "linux": "Tools", "git": "Tools", "kafka": "Tools",
    "rabbitmq": "Tools", "grpc": "Tools", "graphql": "Tools",
    
    # AI/ML & Data
    "spark": "AI/Data", "hadoop": "AI/Data", "pandas": "AI/Data", "numpy": "AI/Data",
    "scikit-learn": "AI/Data", "pytorch": "AI/Data", "tensorflow": "AI/Data", "langchain": "AI/Data",
}
