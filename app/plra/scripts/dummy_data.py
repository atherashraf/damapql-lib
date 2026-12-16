import pandas as pd


DUMMY_CANDIDATES_ROWS = [
    {
        "Sr. No.": 1,
        "roll_no": "DUMMY-001",
        "app_no": "APP-9001",
        "Candidate Name": "Ather Ashraf (PUCIT)",
        "Father Name": "Muhammad Ashraf",
        "Gender": "Male",
        "CNIC": "3520200000001",
        "Email": "ather@pucit.edu.pk",
        "Cell": "03000000001",
        "Address": "PUCIT, Allama Iqbal Campus, Lahore",
        "degree_status": "Relevant",
        "Remarks": "Dummy test candidate 1",
    },
    {
        "Sr. No.": 2,
        "roll_no": "DUMMY-002",
        "app_no": "APP-9002",
        "Candidate Name": "Ather Ashraf (MDA)",
        "Father Name": "Muhammad Ashraf",
        "Gender": "Male",
        "CNIC": "3520200000002",
        "Email": "aashraf@mda.gov.sa",
        "Cell": "03000000002",
        "Address": "Madinah Development Authority, Madinah",
        "degree_status": "Relevant",
        "Remarks": "Dummy test candidate 2",
    },
    {
        "Sr. No.": 3,
        "roll_no": "DUMMY-003",
        "app_no": "APP-9003",
        "Candidate Name": "Ather Ashraf (Gmail)",
        "Father Name": "Muhammad Ashraf",
        "Gender": "Male",
        "CNIC": "3520198310825",
        "Email": "atherashraf@gmail.com",
        "Cell": "03000000003",
        "Address": "Iqbal Town, Lahore",
        "degree_status": "Relevant",
        "Remarks": "Dummy test candidate 3",
    },
    {
        "Sr. No.": 4,
        "roll_no": "DUMMY-004",
        "app_no": "APP-9004",
        "Candidate Name": "Ather Ashraf (Hotmail)",
        "Father Name": "Muhammad Ashraf",
        "Gender": "Male",
        "CNIC": "3520200000004",
        "Email": "ather756@hotmail.com",
        "Cell": "03000000004",
        "Address": "Model Town, Lahore",
        "degree_status": "Relevant",
        "Remarks": "Dummy test candidate 4",
    },
]


def get_dummy_candidates_df() -> pd.DataFrame:
    """Return a DataFrame structured identically to Candidates.xlsx."""
    return pd.DataFrame(DUMMY_CANDIDATES_ROWS)