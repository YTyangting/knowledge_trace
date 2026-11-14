import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from app01.models import Concepts, Problems, Problems2Concepts, ProblemsTest


CLASS_TO_CATEGORY = {
    "class1": 1,
    "class2": 2,
    "class3": 3,
    "class4": 4,
    "class5": 5,
}

CONCEPT_NAMES = {
    1: "加减基础",
    2: "乘除运算",
    3: "分数与百分数",
    4: "复杂方程",
    5: "综合运算",
}


def difficulty_level(raw_score):
    """Map the Math23K operation score into the UI's three difficulty levels."""
    if raw_score <= 14:
        return 0
    if raw_score <= 24:
        return 1
    return 2


class Command(BaseCommand):
    help = "Restore Math23K categories, difficulty levels, titles and relations."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default=str(
                Path(settings.BASE_DIR)
                / "MathProblems"
                / "MathProblems"
                / "combined_data.json"
            ),
        )

    @transaction.atomic
    def handle(self, *args, **options):
        source = Path(options["source"])
        if not source.is_file():
            raise CommandError(f"Math23K metadata file not found: {source}")

        metadata = {}
        with source.open(encoding="utf-8") as source_file:
            for line_number, line in enumerate(source_file, start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                    category = CLASS_TO_CATEGORY[item["classification"]]
                    metadata[str(item["id"])] = (item, category)
                except (KeyError, TypeError, ValueError) as exc:
                    raise CommandError(
                        f"Invalid metadata at {source}:{line_number}: {exc}"
                    ) from exc

        problems = list(Problems.objects.all())
        missing = [problem.id for problem in problems if problem.id not in metadata]
        if missing:
            raise CommandError(
                f"Metadata is missing {len(missing)} database problems; examples: {missing[:5]}"
            )

        for concept_id, name in CONCEPT_NAMES.items():
            concept = Concepts.objects.filter(id=concept_id).first()
            if concept is None:
                concept = Concepts.objects.create(id=concept_id, name=name)
            elif concept.name != name:
                concept.name = name
                concept.save(update_fields=["name"])

        concepts = {concept.id: concept for concept in Concepts.objects.filter(id__in=CONCEPT_NAMES)}
        to_update = []
        for problem in problems:
            item, category = metadata[problem.id]
            problem.category = str(category)
            problem.difficulty = difficulty_level(int(item["difficulty"]))
            problem.title = item["original_text"][:128]
            problem.origin = "Math23K"
            to_update.append(problem)
        Problems.objects.bulk_update(
            to_update,
            ["category", "difficulty", "title", "origin"],
            batch_size=1000,
        )

        existing_relations = set(
            Problems2Concepts.objects.filter(problem_id__in=[p.nid for p in problems])
            .values_list("problem_id", "concept_id")
        )
        relations = []
        for problem in problems:
            category = int(problem.category)
            relation = (problem.nid, concepts[category].nid)
            if relation not in existing_relations:
                relations.append(
                    Problems2Concepts(problem=problem, concept=concepts[category])
                )
        Problems2Concepts.objects.bulk_create(relations, batch_size=1000)

        valid_common_ids = set(
            ProblemsTest.objects.filter(
                testCategory=1,
                problem_id__in=[problem.nid for problem in problems],
            ).values_list("problem_id", flat=True)
        )
        candidates = []
        for category in range(1, 6):
            candidates.extend(
                list(
                    Problems.objects.filter(category=str(category))
                    .order_by("difficulty", "nid")[:3]
                )
            )
        common_rows = [
            ProblemsTest(problem=problem, category=1, testCategory=1)
            for problem in candidates
            if problem.nid not in valid_common_ids
        ]
        ProblemsTest.objects.bulk_create(common_rows)

        self.stdout.write(
            self.style.SUCCESS(
                f"Repaired {len(problems)} problems, created {len(relations)} relations "
                f"and {len(common_rows)} common-test rows."
            )
        )
