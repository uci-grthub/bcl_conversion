"""filldown_and_make_unique_sample_names: _N suffixes are scoped to (Lane, Project).

DRAGEN only needs Sample_ID unique within a lane. A bulk project sequenced on two
lanes (xR903 MossF_RNAseq_32plex on lanes 7 and 8) used to come out as name_1 in
one lane and name_2 in the other, so the customer saw two names per library.
"""
import pandas as pd

from _helpers import load_workflow_defs_function

filldown_and_make_unique_sample_names = load_workflow_defs_function(
    "filldown_and_make_unique_sample_names", "def generate_miseq_samplesheets(")


def _frame(rows):
    return pd.DataFrame(rows, columns=["Lane", "Project", "Sample_Name"])


def test_same_sample_on_two_lanes_keeps_one_name():
    df = _frame([
        (7, "MossF_RNAseq_32plex", "Subj7_Tissue_S2"),
        (7, "MossF_RNAseq_32plex", "SUBJ7_Cereb_S4"),
        (8, "MossF_RNAseq_32plex", "Subj7_Tissue_S2"),
        (8, "MossF_RNAseq_32plex", "SUBJ7_Cereb_S4"),
    ])
    out = filldown_and_make_unique_sample_names(df)
    assert out["Sample_Name"].tolist() == df["Sample_Name"].tolist()


def test_duplicate_within_one_lane_is_suffixed():
    df = _frame([
        (3, "AcmeC_WGS_8plex", "S1"),
        (3, "AcmeC_WGS_8plex", "S1"),
        (3, "AcmeC_WGS_8plex", "S2"),
        (4, "AcmeC_WGS_8plex", "S1"),
    ])
    out = filldown_and_make_unique_sample_names(df)
    assert out["Sample_Name"].tolist() == ["S1_1", "S1_2", "S2", "S1"]


def test_filled_down_names_in_one_lane_are_suffixed():
    df = _frame([
        (2, "AcmeC_WGS_8plex", "S1"),
        (2, "AcmeC_WGS_8plex", None),
    ])
    out = filldown_and_make_unique_sample_names(df)
    assert out["Sample_Name"].tolist() == ["S1_1", "S1_2"]


def test_10x_project_is_never_suffixed():
    df = _frame([
        (1, "KirkK_10xFlexv2_Beta_4plex", "Beta_Flex1"),
        (1, "KirkK_10xFlexv2_Beta_4plex", "Beta_Flex1"),
    ])
    out = filldown_and_make_unique_sample_names(df)
    assert out["Sample_Name"].tolist() == ["Beta_Flex1", "Beta_Flex1"]


def test_without_lane_column_falls_back_to_per_project():
    df = pd.DataFrame({"Project": ["AcmeC_WGS_8plex"] * 2, "Sample_Name": ["S1", "S1"]})
    out = filldown_and_make_unique_sample_names(df)
    assert out["Sample_Name"].tolist() == ["S1_1", "S1_2"]


sanitize_sample_name = load_workflow_defs_function(
    "sanitize_sample_name", "def filldown_and_make_unique_sample_names(",
    start_marker="from naming import")


def test_sanitized_name_has_no_repeated_underscores():
    """The xR903 MossF names as submitted, line breaks and all."""
    assert (sanitize_sample_name("SUBJ7_00000001\n_Olfactory Bulb  &  Tract, S1")
            == "SUBJ7_00000001_Olfactory_Bulb_Tract_S1")
    assert sanitize_sample_name("SUBJ7_00000001\n_Hippo, S2    ") == "SUBJ7_00000001_Hippo_S2"
    assert sanitize_sample_name("a__b___c") == "a_b_c"


def test_sanitize_keeps_hyphens_and_trims_edge_underscores():
    assert sanitize_sample_name("_Amyg/Piriform_") == "Amyg_Piriform"
    assert sanitize_sample_name("Amyg-Piriform") == "Amyg-Piriform"


def test_sanitize_blank_or_symbol_only_falls_back_to_sample():
    assert sanitize_sample_name("") == "Sample"
    assert sanitize_sample_name(float("nan")) == "Sample"
    assert sanitize_sample_name("&&//") == "Sample"


normalize_project_name = load_workflow_defs_function(
    "normalize_project_name", "def filldown_and_make_unique_sample_names(",
    start_marker="from naming import")


def test_project_name_has_no_repeated_underscores():
    assert normalize_project_name("MossF RNAseq, 32plex ") == "MossF_RNAseq_32plex"
    assert normalize_project_name("KirkK__10x3V4  GEX/Otherlab_4") == "KirkK_10x3V4_GEX_Otherlab_4"


def test_clean_project_name_is_unchanged():
    """Names that were already safe keep their exact folder name."""
    assert normalize_project_name("BaskK_10xMultiome_GEX_010126") == "BaskK_10xMultiome_GEX_010126"
    assert normalize_project_name("Acme-C_WGS_8plex") == "Acme-C_WGS_8plex"
