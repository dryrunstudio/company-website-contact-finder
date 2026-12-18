"""The files Apify reads must stay in step with what the code really takes in and puts out."""
import asyncio
import glob
import json
from pathlib import Path

import jsonschema

from contact_extractor.crawl import Options, SiteState, build_record
from contact_extractor.main import EVENT, clean_inputs

ROOT = Path(__file__).resolve().parent.parent
DATASET = json.loads((ROOT / ".actor/dataset_schema.json").read_text(encoding="utf-8"))
INPUT = json.loads((ROOT / ".actor/input_schema.json").read_text(encoding="utf-8"))
ACTOR = json.loads((ROOT / ".actor/actor.json").read_text(encoding="utf-8"))


def test_every_output_field_is_described_and_typed_right():
    empty = build_record(SiteState(raw_input="not a site", status="invalid-input"), Options())
    described = set(DATASET["fields"]["properties"])
    assert set(empty) == described
    jsonschema.validate(empty, DATASET["fields"])
    for view in DATASET["views"].values():
        assert set(view["transformation"]["fields"]) <= described
        assert set(view["display"]["properties"]) == set(view["transformation"]["fields"])


def test_saved_trial_records_fit_the_schema():
    checked = 0
    for path in glob.glob(str(ROOT / "eval" / "*results*.json")):
        for record in json.loads(Path(path).read_text(encoding="utf-8"))["records"]:
            jsonschema.validate(record, DATASET["fields"])
            checked += 1
    print("records checked:", checked)


def test_input_schema_matches_the_code():
    assert INPUT["required"] == ["websites"] and INPUT["schemaVersion"] == 1
    assert set(INPUT["properties"]) == {"websites", "maxPagesPerWebsite", "defaultCountry", "genericEmailsOnly",
                                        "checkEmailDomain", "respectRobotsTxt", "maxConcurrency"}
    for name, spec in INPUT["properties"].items():
        assert {"title", "type", "description"} <= set(spec), name
    assert ACTOR["input"] == "./input_schema.json" and ACTOR["storages"]["dataset"] == "./dataset_schema.json"
    assert EVENT == "website-with-contacts"


def test_clean_inputs_drops_repeats_and_reads_pasted_lists():
    sites, repeats = clean_inputs(["Example.com", "https://www.example.com/", {"url": "firma.de"}, "a.com, b.com\nc.com", "", None])
    assert sites == ["Example.com", "firma.de", "a.com", "b.com", "c.com"] and repeats == 1


def test_clean_inputs_spots_www_twins_and_keeps_a_line_without_an_address_whole():
    sites, repeats = clean_inputs(["gnu.org", "www.gnu.org", "WWW.GNU.ORG/", "not a website",
                                   "Acme Inc. https://acme.com", "a.com b.org", "see firma.de."])
    assert sites == ["gnu.org", "not a website", "https://acme.com", "a.com", "b.org", "firma.de"] and repeats == 2


def test_clean_inputs_keeps_an_address_with_commas_in_one_piece():
    sites, repeats = clean_inputs(["shop.pl/pl/list,id,1240", "a.com,b.org;c.net", "x.com, y.com"])
    assert sites == ["shop.pl/pl/list,id,1240", "a.com", "b.org", "c.net", "x.com", "y.com"] and repeats == 0


def test_output_file_is_declared_and_points_at_the_results():
    name = ACTOR.get("output") or ACTOR.get("outputSchema")
    doc = json.loads((ROOT / ".actor" / Path(name).name).read_text(encoding="utf-8"))
    assert doc["actorOutputSchemaVersion"] == 1
    assert doc["properties"]["results"]["template"] == "{{links.apiDefaultDatasetUrl}}/items"
