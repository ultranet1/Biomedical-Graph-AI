# (Patient)-[:DIAGNOSED_WITH|PRESCRIBED|UNDERGOING|REPORTS|ALLERGIC_TO]->(Disease|Drug|Treatment|Symptom)
# (Drug)-[:TREATS|CONTRAINDICATED_IN]->(Disease), (Drug)-[:HAS_SIDE_EFFECT]->(Symptom)
# (Drug)-[:INTERACTS_WITH]-(Drug) is stored once and read in both directions.
# Symptom nodes double as side effects, so a symptom can be traced to a disease or a drug.

LABELS = ("Patient", "Disease", "Drug", "Treatment", "Symptom")
FULLTEXT_INDEX = "entity_search"

CONSTRAINTS = [f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
               for label in LABELS]

INDEXES = [f"CREATE INDEX {label.lower()}_name IF NOT EXISTS FOR (n:{label}) ON (n.name)" for label in LABELS] + [
    f"CREATE FULLTEXT INDEX {FULLTEXT_INDEX} IF NOT EXISTS FOR (n:{'|'.join(LABELS)}) ON EACH [n.name, n.search_text]"
]
