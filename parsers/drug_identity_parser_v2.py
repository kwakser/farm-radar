"""Stage 2: conservative PubChem identity resolution. Python 3.10+, requests."""
import argparse
import csv
import json
import re
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote
import requests

ROOT = Path(__file__).resolve().parent.parent / "data"
BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
DOSE = r"(?:\d+(?:\.\d+)?|\.\d+)\s*(?:mcg/kg|mg/kg|µg/kg|gbq|mbq|kbq|mci|uci|mcg|mg|µg|g|%)(?![a-z/])"
def norm(s):
    return " ".join(s.casefold().split())

def candidate(s):
    s = norm(s)
    s = re.sub(r"^"+DOSE+r"\s*(?:\("+DOSE+r"\))?\s*(?:of\s+)?", "", s)
    s = re.sub(r"^\d+\.(?=[a-z])", "", s)
    s = re.sub(r"^\d+\s+months?\s+of\s+", "", s)
    s = re.sub(r"\s+given\s+days?.*$", "", s)
    s = re.sub(r"\s+(?:injection\s+)?(?:dose\s+)?group\s+\d+(?:\s*\(n=\d+\))?$", "", s)
    s = re.sub(r"\s+(?:injection|tablets?|capsules?|pet/ct|pet ct|pet scan|pet)$", "", s)
    s = re.sub(r"\s+"+DOSE+r"$", "", s)
    return s.strip(" ,")

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        if any(None in r or any(v is None for v in r.values()) for r in rows):
            raise ValueError(f"Malformed CSV: {path}")
        return rows

def write_csv(path, rows, fields):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)

class PubChem:
    def __init__(self, path):
        self.path = path
        self.cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.session = requests.Session()
    def get(self, endpoint):
        if endpoint in self.cache:
            return self.cache[endpoint]
        for attempt in range(4):
            time.sleep(.35)
            try:
                r = self.session.get(BASE+endpoint, timeout=40)
                if r.status_code == 404:
                    result = None
                elif r.status_code == 200:
                    result = r.json()
                else:
                    raise requests.RequestException(f"HTTP {r.status_code}")
                self.cache[endpoint] = result
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)
                return result
            except (requests.RequestException, ValueError):
                if attempt == 3:
                    raise
                time.sleep(2**attempt)
    def lookup(self, name):
        data = self.get("/compound/name/"+quote(name, safe="")+"/cids/JSON?name_type=complete")
        return data["IdentifierList"]["CID"] if data else []

def useful_alias(term):
    return bool(term and not re.search(r"\b(?:group|dose|block|arm|cohort|treatment)\b", term)
                and not re.fullmatch(DOSE, term))

def resolve(row, aliases, api):
    name = norm(row["canonical_name"])
    clean = candidate(name)
    if not clean or re.fullmatch(DOSE, name):
        return clean, "nun", "unresolved_name", ""
    if clean in {"placebo", "sham", "no treatment"}:
        return clean, "nun", "not_a_drug", ""
    try:
        ids = api.lookup(name)
        if len(ids) > 1:
            return clean, "nun", "ambiguous", json.dumps(ids)
        # Accept cleaned names only if the removed text is dosage/form/schedule.
        # Other aliases remain evidence, not automatic identity.
        if not ids and clean != name:
            ids = api.lookup(clean)
        if len(ids) == 1:
            cid = ids[0]
            data = api.get(f"/compound/cid/{cid}/synonyms/JSON")
            synonyms = {norm(x) for item in (data or {}).get("InformationList", {}).get("Information", [])
                        for x in item.get("Synonym", [])}
            if name in synonyms or clean in synonyms:
                return clean, str(cid), "matched", json.dumps({"synonym":clean,"cid":cid})
            return clean, "nun", "review_candidate", json.dumps({clean:ids})
        if len(ids)>1:
            return clean, "nun", "ambiguous", json.dumps(ids)
        proposals = {}
        for term in sorted(aliases):
            if not useful_alias(term) or term in {name,clean} or len(term)>250:
                continue
            found = api.lookup(term)
            if found:
                proposals[term] = found
        if proposals:
            return clean, "nun", "review_candidate", json.dumps(proposals, ensure_ascii=False)
        return clean, "nun", "not_found", ""
    except (requests.RequestException, ValueError, KeyError) as e:
        return clean, "nun", "api_error", str(e)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=ROOT)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--trials-file", type=Path)
    parser.add_argument("--previous-verified", type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    d = args.data_dir
    registry = read_csv(d/"drug_registry.csv")
    links = read_csv(d/"drug_trial_links.csv")
    ids = {r["drug_id"] for r in registry}
    if len(ids)!=len(registry) or any(r["drug_id"] not in ids for r in links):
        raise ValueError("Duplicate registry IDs or orphan links")
    source = args.trials_file
    if source is None:
        choices = list(d.glob("clinical_trials_[0-9]*_[0-9]*.json"))
        if len(choices)>1: parser.error("Specify --trials-file")
        source = choices[0] if choices else d/"prostate_trials_2010_2025.json"
    raw = json.loads(source.read_text(encoding="utf-8-sig"))
    alias_index = defaultdict(set)
    for study in raw:
        ps = study.get("protocolSection", {})
        nct = ps.get("identificationModule", {}).get("nctId")
        for i in ps.get("armsInterventionsModule", {}).get("interventions", []):
            alias_index[nct, norm(i.get("name",""))].update(norm(a) for a in i.get("otherNames",[]) if isinstance(a,str))
    aliases = defaultdict(set)
    for link in links:
        aliases[link["drug_id"]].update(alias_index[link["nct_id"], norm(link["original_name"])])
    api = PubChem(args.cache or d/"identity_cache.json")
    out = d/"drug_registry_verified_v2.csv"
    prior = {}
    for path in (args.previous_verified, out):
        if path is not None and path.exists():
            for r in read_csv(path):
                if r["identity_status"] not in {"pending", "api_error"}:
                    prior[r["drug_id"]] = r
    active = {l["drug_id"] for l in links}
    reused = 0
    fields = list(dict.fromkeys(list(registry[0])+["candidate_name","match_evidence"]))
    results = []
    processed = 0
    for row in registry:
        old = prior.get(row["drug_id"])
        if old and old["canonical_name"]==row["canonical_name"] and old["identity_status"] not in {"pending","api_error"}:
            results.append({**row, **{k:old[k] for k in ("pubchem_cid","identity_status","candidate_name","match_evidence")}})
            reused += 1
            continue
        if row["drug_id"] not in active:
            results.append({**row,"candidate_name":candidate(row["canonical_name"]),"match_evidence":""})
            continue
        if args.limit is not None and processed >= args.limit:
            results.append({**row,"candidate_name":candidate(row["canonical_name"]),"match_evidence":""})
            continue
        clean,cid,status,evidence = resolve(row, aliases[row["drug_id"]], api)
        results.append({**row,"candidate_name":clean,"pubchem_cid":cid,"identity_status":status,"match_evidence":evidence})
        processed += 1
        print(f'{processed}: {row["drug_id"]} {row["canonical_name"]} -> {status} ({cid})', flush=True)
        # Checkpoint all rows, including unprocessed ones.
        tail = []
        for r in registry[len(results):]:
            prev = prior.get(r["drug_id"])
            tail.append({**r, **{k:prev[k] for k in ("pubchem_cid","identity_status","candidate_name","match_evidence")}} if prev and prev["canonical_name"]==r["canonical_name"] else r)
        write_csv(out, results+tail, fields)
    write_csv(out, results, fields)
    write_csv(d/"identity_review_v2.csv", [r for r in results if r["identity_status"] not in {"matched","pending"}], fields)
    # No automatic merging: same CID may describe different formulations.
    mapping = [{"original_drug_id":r["drug_id"],"verified_drug_id":r["drug_id"],"canonical_name":r["canonical_name"]} for r in results]
    write_csv(d/"drug_id_mapping_v2.csv", mapping, ["original_drug_id","verified_drug_id","canonical_name"])
    write_csv(d/"drug_trial_links_verified_v2.csv", links, list(links[0]))
    groups = defaultdict(list)
    for r in results:
        if r["identity_status"]=="matched":
            groups[r["pubchem_cid"]].append(r["drug_id"])
    write_csv(d/"identity_duplicate_candidates_v2.csv", [{"pubchem_cid":cid,"drug_ids":";".join(group)} for cid,group in groups.items() if len(group)>1], ["pubchem_cid","drug_ids"])
    by_name = defaultdict(list)
    ncts = defaultdict(set)
    for link in links:
        ncts[link["drug_id"]].add(link["nct_id"])
    for r in results:
        if r["identity_status"] in {"matched","not_found"} and r["candidate_name"]:
            by_name[r["candidate_name"]].append(r)
    proposals = []
    for name, group in by_name.items():
        if len(group)<2:
            continue
        common = set.intersection(*(ncts[r["drug_id"]] for r in group))
        cids = {r["pubchem_cid"] for r in group}
        if len(cids)==1 and (common or "nun" not in cids):
            proposals.append({"candidate_name":name,"drug_ids":";".join(r["drug_id"] for r in group),
                              "pubchem_cid":next(iter(cids)),
                              "shared_nct_ids":";".join(sorted(common)),
                              "unique_study_count":len(set.union(*(ncts[r["drug_id"]] for r in group)))})
    write_csv(d/"identity_group_candidates_v2.csv", proposals,
              ["candidate_name","drug_ids","pubchem_cid","shared_nct_ids","unique_study_count"])
    from collections import Counter
    print("Statuses:", dict(Counter(r["identity_status"] for r in results)))
    print("Reused:", reused, "Active:", len(active), "Newly processed:", processed)

if __name__ == "__main__":
    main()
