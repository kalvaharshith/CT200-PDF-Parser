import re
from typing import List
from models.schemas import TestCase

def generate_local_test_cases(node_id: str, heading: str, body: str) -> List[TestCase]:
    """
    Intelligently generates 3-5 realistic QA test cases from a document node's content.
    Analyzes heading and body text for thresholds, error codes, safety warnings,
    measurements, and sequences.
    """
    heading_lower = heading.lower()
    body_lower = body.lower()
    
    test_cases: List[TestCase] = []
    
    # 1. Look for Error Codes (e.g. E1, E2, E3, E-1, etc.)
    error_matches = re.findall(r'\b(e\s*\d+|error\s*\d+)\b', body_lower)
    # Deduplicate
    error_codes = sorted(list(set(error_matches)))
    
    # 2. Look for Numerical values / Thresholds (e.g., 15%, 10%, 299 mmHg, 40-199 bpm)
    numeric_specs = re.findall(r'\b\d+(?:\.\d+)?\s*(?:mmHg|bpm|beats/min|%|v|cm)\b', body)
    
    # Let's generate specific test cases based on found structures

    # --- CATEGORY A: Error Codes & Alarms ---
    if error_codes:
        for idx, err in enumerate(error_codes[:2]):
            err_upper = err.upper()
            test_cases.append(
                TestCase(
                    test_case_id=f"tc_err_{node_id}_{idx+1}",
                    title=f"Verify Device Alert for {err_upper} Condition",
                    preconditions="Device is powered on with pressure simulator connected.",
                    steps=[
                        f"Simulate conditions that trigger {err_upper} warning (e.g., motion or line blockage).",
                        "Initiate standard measurement sequence.",
                        f"Verify if the device halts operation and displays the warning code: {err_upper}."
                    ],
                    expected_result=f"System halts inflation/reading immediately, triggers deflation, and shows {err_upper}.",
                    priority="High",
                    requirement_reference=node_id
                )
            )

    # --- CATEGORY B: Specification & Measurement Thresholds ---
    if "spec" in heading_lower or "parameter" in heading_lower or numeric_specs:
        specs_to_test = numeric_specs[:3] if len(numeric_specs) >= 3 else (numeric_specs + ["40 to 199 bpm", "0 to 299 mmHg"])
        for idx, spec in enumerate(specs_to_test[:2]):
            test_cases.append(
                TestCase(
                    test_case_id=f"tc_spec_{node_id}_{idx+1}",
                    title=f"Verify Boundary Limits for {spec}",
                    preconditions="CardioTrack calibration rig attached to standard monitor module.",
                    steps=[
                        f"Configure target simulator value to lower bounds of {spec}.",
                        "Trigger measurement cycle and record output accuracy.",
                        f"Configure target simulator value to upper bounds of {spec}.",
                        "Trigger measurement cycle and verify readout deviation."
                    ],
                    expected_result=f"System measures target values with deviation within ±5% tolerance limits.",
                    priority="High",
                    requirement_reference=node_id
                )
            )

    # --- CATEGORY C: Safety Instructions / Warnings / Contraindications ---
    if "warning" in body_lower or "caution" in body_lower or "contraindication" in heading_lower or "should not" in body_lower:
        test_cases.append(
            TestCase(
                test_case_id=f"tc_safety_{node_id}_1",
                title="Verify Contraindication and Safety Labels",
                preconditions="Standard product packaging and labeling inspections setup.",
                steps=[
                    "Inspect manual warnings, quick start guide, and device casing stickers.",
                    "Verify notice stating the device must not be used on neonates/infants."
                ],
                expected_result="Labels and user documents state limitations clearly.",
                priority="High",
                requirement_reference=node_id
            )
        )

    # --- CATEGORY D: Operating Sequences / Memory ---
    if "memory" in heading_lower or "store" in body_lower or "average" in body_lower:
        test_cases.append(
            TestCase(
                test_case_id=f"tc_seq_{node_id}_mem",
                title="Verify Measurement Record Persistence and Memory Retrieval",
                preconditions="Monitor has no stored historic logs.",
                steps=[
                    "Trigger 3 consecutive measurement cycles.",
                    "Record systolic, diastolic, and pulse readouts.",
                    "Press MEMORY button and verify order of output results.",
                    "Verify three-reading average accuracy calculations."
                ],
                expected_result="Reads are recorded chronologically. Memory average matches mathematical mean.",
                priority="Medium",
                requirement_reference=node_id
            )
        )

    # --- CATEGORY E: Cuff Wrapping & Inflation Sequence ---
    if "cuff" in body_lower or "inflation" in body_lower or "wrap" in body_lower:
        test_cases.append(
            TestCase(
                test_case_id=f"tc_seq_{node_id}_cuff",
                title="Verify Cuff Overpressure Automatic Deflation Safety Release",
                preconditions="Device is connected to an adjustable pressure chamber.",
                steps=[
                    "Inflate cuff simulation system past normal operating limits (299 mmHg).",
                    "Monitor emergency exhaust release trigger timing."
                ],
                expected_result="Emergency exhaust valve opens within 1.5 seconds, deflating cuff fully.",
                priority="Critical",
                requirement_reference=node_id
            )
        )

    # --- FALLBACK / DYNAMIC TEMPLATES ---
    # Ensure we always return between 3 and 5 test cases
    if len(test_cases) < 3:
        # Fallback 1: Battery & Power (if specs or battery mentioned)
        if "battery" in body_lower or "power" in body_lower:
            test_cases.append(
                TestCase(
                    test_case_id=f"tc_fallback_{node_id}_bat",
                    title="Verify Low Battery Warning Indicator",
                    preconditions="Adjustable external DC power supply connected.",
                    steps=[
                        "Set supply voltage to mimic normal battery charge (approx 6.0V).",
                        "Ramp down supply voltage simulating battery discharge.",
                        "Observe LCD screen output warning thresholds."
                    ],
                    expected_result="Low battery warning icon triggers when capacity falls below specified limits.",
                    priority="High",
                    requirement_reference=node_id
                )
            )
        
        # Fallback 2: Auto-increment Inflation
        if len(test_cases) < 3:
            test_cases.append(
                TestCase(
                    test_case_id=f"tc_fallback_{node_id}_infl",
                    title="Verify Auto-Inflation Increment",
                    preconditions="Arm cuff mounted on artificial pressure load.",
                    steps=[
                        "Simulate high systolic threshold measurement.",
                        "Verify device auto-increases inflation in specified step increments (30-40 mmHg)."
                    ],
                    expected_result="Inflation automatically bumps target pressure up to maximum 299 mmHg limit.",
                    priority="Medium",
                    requirement_reference=node_id
                )
            )

        # Fallback 3: General Requirement Verification
        while len(test_cases) < 3:
            idx = len(test_cases) + 1
            test_cases.append(
                TestCase(
                    test_case_id=f"tc_gen_{node_id}_{idx}",
                    title=f"Verify {heading.strip()} Operation & Verification",
                    preconditions="Device is running under default test conditions.",
                    steps=[
                        f"Operate device matching instructions in section '{heading.strip()}'.",
                        "Check for any abnormal visual indicators or sequence anomalies."
                    ],
                    expected_result="Device operates strictly matching performance specifications.",
                    priority="Medium",
                    requirement_reference=node_id
                )
            )

    # Trim to maximum of 5 if we somehow have too many
    return test_cases[:5]
