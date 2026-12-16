import random
from typing import List

from app.plra.models import AssessmentTeam, Candidate, ProblemSet
from digitalarzengine.utils.singletons import da_logger
from settings import APP_MODE


def seed_dummy_problem_sets(assessment_type: str = "AD_Survey") -> None:
    """Create sample ProblemSets in Development mode if none exist."""
    dummy_sets = [
        {
            "code": "PS-01",
            "title": "Cadastral Georeferencing & Boundary Reconciliation - Mouza A",
            "mouza_name": "Mouza Kotla",
            "district_name": "Sheikhupura",
            "difficulty_tier": 1,
            "mussavi_file_path": "problem_sets/PS-01/mussavi_kotla.tif",
            "mouza_boundary_path": "problem_sets/PS-01/mouza_kotla.gpkg",
        },
        {
            "code": "PS-02",
            "title": "Tri-Junction Verification & Parcel Topology - Mouza B",
            "mouza_name": "Mouza Chak 42",
            "district_name": "Sargodha",
            "difficulty_tier": 2,
            "mussavi_file_path": "problem_sets/PS-02/mussavi_chak42.tif",
            "mouza_boundary_path": "problem_sets/PS-02/mouza_chak42.gpkg",
        },
    ]

    with ProblemSet.managed_session() as session:
        for item in dummy_sets:
            if not session.query(ProblemSet).filter_by(code=item["code"]).first():
                ps = ProblemSet(**item, assessment_type=assessment_type)
                ps.save(session)
        session.commit()


def _partition_candidates_into_teams(
    candidates: List[Candidate],
    team_size: int,
    seed: int = 42,
) -> List[List[Candidate]]:
    """
    Partition eligible candidates into teams of `team_size` while honoring
    gender collaboration preferences and avoiding single-female isolation.
    """
    rng = random.Random(seed)

    females_same = [
        c for c in candidates
        if c.gender == "Female" and c.collaboration_preference == "same_gender"
    ]
    females_open = [
        c for c in candidates
        if c.gender == "Female" and c.collaboration_preference != "same_gender"
    ]
    males_and_others = [
        c for c in candidates
        if c.gender != "Female"
    ]

    rng.shuffle(females_same)
    rng.shuffle(females_open)
    rng.shuffle(males_and_others)

    teams: List[List[Candidate]] = []

    # 1. Dedicated same-gender female teams
    while len(females_same) >= team_size:
        teams.append([females_same.pop() for _ in range(team_size)])

    females_open = females_same + females_open

    num_total_teams = max(1, (len(candidates) + team_size - 1) // team_size)
    remaining_slots = num_total_teams - len(teams)

    # 2. Place remaining females in pairs (>= 2 per team) to avoid isolation
    mixed_buckets: List[List[Candidate]] = [[] for _ in range(remaining_slots)]
    bucket_idx = 0
    while len(females_open) >= 2 and remaining_slots > 0:
        mixed_buckets[bucket_idx].append(females_open.pop())
        mixed_buckets[bucket_idx].append(females_open.pop())
        bucket_idx = (bucket_idx + 1) % remaining_slots

    if females_open and remaining_slots > 0:
        target_bucket = next(
            (b for b in mixed_buckets if len(b) > 0 and len(b) < team_size),
            mixed_buckets[0],
        )
        target_bucket.append(females_open.pop())

    # 3. Fill remaining capacity with male/other candidates
    for bucket in mixed_buckets:
        while len(bucket) < team_size and males_and_others:
            bucket.append(males_and_others.pop())
        if bucket:
            teams.append(bucket)

    # 4. Distribute any overflow candidates to the smallest teams
    leftovers = males_and_others + females_open
    for cand in leftovers:
        smallest_team = min(teams, key=len)
        smallest_team.append(cand)

    return teams


def _pick_problem_set_for_team(
    team_members: List[Candidate],
    problem_sets: List[ProblemSet],
    usage_counts: dict[int, int],
) -> ProblemSet:
    """
    Select the least-used ProblemSet (balancing difficulty tiers) while avoiding
    assigning a Mouza from any team member's home district/address.
    """
    member_addresses = " ".join((m.address or "").lower() for m in team_members)

    def conflict_score(ps: ProblemSet) -> tuple[int, int, int]:
        has_district_overlap = (
            1 if (ps.district_name and ps.district_name.lower() in member_addresses) else 0
        )
        return (
            usage_counts[ps.id],
            has_district_overlap,
            ps.difficulty_tier,
        )

    chosen = min(problem_sets, key=conflict_score)
    usage_counts[chosen.id] += 1
    return chosen


def allocate_teams_and_tasks(
    assessment_type: str = "AD_Survey",
    team_size: int = 5,
    reset_existing: bool = False,
    seed: int = 42,
):
    """
    Assign eligible unassigned candidates into teams and map each team to a ProblemSet.
    """
    if APP_MODE != "Production":
        seed_dummy_problem_sets(assessment_type=assessment_type)
        if team_size == 5:
            with Candidate.managed_session() as s:
                total_elig = s.query(Candidate).filter_by(
                    assessment_type=assessment_type, is_eligible=True
                ).count()
                if 0 < total_elig < 5:
                    team_size = 2
                    da_logger.info(
                        f"Dev mode detected ({total_elig} candidates): using team_size={team_size}."
                    )

    with Candidate.managed_session() as session:
        if reset_existing:
            session.query(Candidate).filter_by(assessment_type=assessment_type).update(
                {"team_id": None}, synchronize_session=False
            )
            session.query(AssessmentTeam).filter_by(assessment_type=assessment_type).delete(
                synchronize_session=False
            )
            session.flush()

        problem_sets = (
            session.query(ProblemSet)
            .filter_by(assessment_type=assessment_type, is_active=True)
            .order_by(ProblemSet.difficulty_tier.asc(), ProblemSet.code.asc())
            .all()
        )
        if not problem_sets:
            raise RuntimeError(
                f"No active ProblemSets found for assessment_type={assessment_type!r}. "
                "Add ProblemSets before allocating teams."
            )

        unassigned = (
            session.query(Candidate)
            .filter(
                Candidate.assessment_type == assessment_type,
                Candidate.is_eligible.is_(True),
                Candidate.team_id.is_(None),
            )
            .order_by(Candidate.id.asc())
            .all()
        )

        if not unassigned:
            da_logger.info("No unassigned eligible candidates found.")
            return

        existing_team_count = (
            session.query(AssessmentTeam)
            .filter_by(assessment_type=assessment_type)
            .count()
        )

        usage_counts = {ps.id: 0 for ps in problem_sets}
        for existing_team in (
            session.query(AssessmentTeam)
            .filter_by(assessment_type=assessment_type)
            .all()
        ):
            if existing_team.problem_set_id in usage_counts:
                usage_counts[existing_team.problem_set_id] += 1

        grouped_teams = _partition_candidates_into_teams(
            candidates=unassigned,
            team_size=team_size,
            seed=seed,
        )

        for idx, members in enumerate(grouped_teams, start=existing_team_count + 1):
            team_code = f"TEAM-{idx:02d}"
            chosen_ps = _pick_problem_set_for_team(members, problem_sets, usage_counts)

            team = AssessmentTeam(
                team_code=team_code,
                assessment_type=assessment_type,
                problem_set_id=chosen_ps.id,
            )
            session.add(team)
            session.flush()

            for member in members:
                member.team_id = team.id

            member_names = ", ".join(m.full_name or m.cnic for m in members)
            da_logger.info(
                f"Created {team_code} [{member_names}] -> {chosen_ps.code} ({chosen_ps.mouza_name})"
            )

        session.commit()

    da_logger.success(
        f"Team & task allocation complete: {len(grouped_teams)} teams created for {len(unassigned)} candidates."
    )