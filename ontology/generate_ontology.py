import requests
import argparse
import gzip
import json
import os
import shutil
from datetime import date
from ontology.ntr_terms import (
    ntr_assays,
    ntr_biosamples
)
from ontology.manual_slims import manual_slims
from ontology.base_slims import base_slims
from ontology.ontology_assets import (
    ONTOLOGY_ASSET_DICT,
    METADATA_AUTHORITY,
    get_igvf_portal_ontology_files_dir,
    is_catalog_only,
)
from ontology.inspector import (
    INTERSECTION_OF,
    Inspector,
    N,
    OBO,
    OWL,
    RDF_FIRST,
    RDF_REST,
    SOME_VALUES_FROM,
    SUBCLASS,
    is_blank,
    node_text,
)


IGVF_API_BASE = 'https://api.data.igvf.org'


PREFERRED_NAME = {
    'OBI:0002117': 'WGS',
    'OBI:0001247': 'genotyping HTS',
    'OBI:0001332': 'DNAme array',
    'OBI:0001335': 'microRNA counts',
    'OBI:0001463': 'RNA microarray',
    'OBI:0001863': 'WGBS',
    'OBI:0001923': 'MS-MS',
    'OBI:0001271': 'RNA-seq',
    'OBI:0000716': 'ChIP-seq',
    'OBI:0001853': 'DNase-seq',
    'OBI:0001920': 'Repli-seq',
    'OBI:0001864': 'RAMPAGE',
    'OBI:0001393': 'genotyping array',
    'OBI:0002042': 'Hi-C',
    'OBI:0002457': 'PRO-seq',
    'OBI:0002458': '4C',
    'OBI:0002629': 'direct RNA-seq',
    'OBI:0002144': 'Circulome-seq',
    'OBI:0002459': 'genotyping HiC',
    'OBI:0002675': 'MPRA',
    'OBI:0002571': 'polyA plus RNA-seq',
    'OBI:0002572': 'polyA minus RNA-seq',
    'OBI:0002631': 'scRNA-seq',
    'OBI:0002112': 'small RNA-seq',
    'OBI:0002083': 'enhancer reporter assay',
    'OBI:0002762': 'snATAC-seq',
    'OBI:0002764': 'scATAC-seq',
    'OBI:0002038': 'Ribo-seq',
    'OBI:0002984': 'capture Hi-C',
    'OBI:0003033': 'CUT&RUN',
    'OBI:0003034': 'CUT&Tag'
    }


OBO_ID_PREFIX = 'http://purl.obolibrary.org/obo/'


def getTermId(term):
    """OBO Library local names become CURIEs. A numeric local name keeps the previous path segment."""
    term_string = node_text(term)
    if '#' in term_string:
        head, local = term_string.split('#', 1)
    elif '/' in term_string:
        head, local = term_string.rsplit('/', 1)
    else:
        return term_string
    if local.isdigit():
        previous = head.rstrip('/').rsplit('/', 1)[-1]
        return f'{previous}:{local}'
    # OBA_VT0001102 and PR_P08246 are CURIEs even though the code is not all digits.
    if term_string.startswith(OBO_ID_PREFIX):
        return local.replace('_', ':')
    prefix, underscore, digits = local.partition('_')
    if underscore and digits.isdigit() and prefix[:1].isalpha() and prefix.isalnum():
        return f'{prefix}:{digits}'
    return local


def can_set_metadata(term_id, ontology_key):
    """Return True if this file may set name/definition for term_id."""
    if ':' not in term_id:
        return True
    prefix = term_id.split(':', 1)[0]
    authority = METADATA_AUTHORITY.get(prefix)
    if authority is None:
        return True
    return authority == ontology_key


def apply_term_metadata(terms, term_id, data, label_subject, ontology_key):
    """Descriptive fields come from the namespace authority and from this term's uri."""
    if not uses_term_uri(terms, term_id, label_subject):
        return
    if not can_set_metadata(term_id, ontology_key):
        return

    terms[term_id]['is_obsolete'] = terms[term_id].get('is_obsolete', False) or data.is_obsolete(label_subject)

    prefix = term_id.split(':', 1)[0] if ':' in term_id else None
    for field, value in data.definition_fields(label_subject, ontology_key).items():
        if prefix in METADATA_AUTHORITY:
            terms[term_id][field] = value
        elif not terms[term_id].get(field):
            terms[term_id][field] = value

    label = data.preferred_label(label_subject)
    if label:
        terms[term_id]['name'] = label

    if PREFERRED_NAME.get(term_id):
        terms[term_id]['preferred_name'] = PREFERRED_NAME.get(term_id)


def drop_terms_without_name(terms):
    """Remove terms that never got a name (retired/missing in their authority OWL)."""
    for term_id in [
        tid for tid, entry in terms.items()
        if not str(entry.get('name') or '').strip()
    ]:
        del terms[term_id]


def getAncestors(parents, terms, key):
    visited = []
    queue = parents.copy()
    while queue:
        ancestor = queue.pop()
        if ancestor in terms:
            visited.append(ancestor)
            parents_of_ancestor = terms[ancestor][key]
            for parent in parents_of_ancestor:
                if parent not in visited and parent not in queue:
                    queue.append(parent)
    return list(set(visited))


def getBaseSlims(term, slimType, slim_candidates):
    base_slim_names = []
    slimTerms = base_slims[slimType]
    for slimTerm_key in slimTerms:
        if slimTerm_key in slim_candidates:
            base_slim_names.append(slimTerms[slimTerm_key])
    if slimType in manual_slims:
        # Overrides all Ontology based-slims
        shims_override = manual_slims[slimType].get(term, [])
        if shims_override:
            return shims_override
    return list(set(base_slim_names))

def get_igvf_released_file(file_set_accession):
    """Return the released reference-file object from an IGVF curated set."""
    url = f'{IGVF_API_BASE}/curated-sets/{file_set_accession}/'
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    files = response.json().get('files') or []
    released = [f for f in files if f.get('status') == 'released']
    if not released:
        raise RuntimeError(
            f'No released file found in curated set {file_set_accession}'
        )
    if len(released) > 1:
        accessions = ', '.join(f.get('accession', '?') for f in released)
        raise RuntimeError(
            f'Expected one released file in curated set {file_set_accession}, '
            f'found {len(released)}: {accessions}'
        )
    return released[0]


def get_igvf_download_url(file_obj):
    """Build absolute download URL from an IGVF file object's href."""
    href = file_obj.get('href')
    if not href:
        raise RuntimeError(
            f"Released file {file_obj.get('accession')} has no href"
        )
    if href.startswith('http://') or href.startswith('https://'):
        return href
    return IGVF_API_BASE + href


def download_and_gunzip_ontology_file(url, local_path):
    """Download a gzipped ontology file from IGVF and write the unzipped OWL/OBO."""
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    gzip_path = local_path + '.gz'
    print(f'Downloading {url}')
    print(f'Saving gzip to {gzip_path}')
    response = requests.get(url, stream=True, timeout=600)
    response.raise_for_status()
    with open(gzip_path, 'wb') as outfile:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            if chunk:
                outfile.write(chunk)

    print(f'Unzipping to {local_path}\n')
    with gzip.open(gzip_path, 'rb') as src, open(local_path, 'wb') as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    return local_path


def get_local_ontology_path(owl_file_name, force=False):
    """Return local OWL/OBO path from IGVF portal cache, downloading if needed."""
    if is_catalog_only(owl_file_name):
        raise ValueError(
            f'{owl_file_name} is catalog_only and is not used by generate_ontology'
        )

    asset = ONTOLOGY_ASSET_DICT[owl_file_name]
    local_file_name = asset['local_file_name']
    local_path = os.path.join(
        get_igvf_portal_ontology_files_dir(),
        local_file_name,
    )

    if os.path.isfile(local_path) and not force:
        print(f'Using cached file: {local_path}\n')
        return local_path

    file_set = asset['file_set']
    released_file = get_igvf_released_file(file_set)
    download_url = get_igvf_download_url(released_file)
    print(
        f"{local_file_name}: curated set {file_set}, "
        f"released file {released_file.get('accession')}"
    )
    return download_and_gunzip_ontology_file(download_url, local_path)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Generate ontology JSON from IGVF portal ontology files.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  %(prog)s
  %(prog)s --force-download""",
    )
    parser.add_argument(
        '--force-download',
        action='store_true',
        help=(
            'Re-download ontology files from the IGVF portal even when cached '
            'copies exist in ontology_files_from_igvf_portal/.'
        ),
    )
    return parser.parse_args(argv)


# Edges copied from a class. A different IRI must not leave these on the term.
EDGE_FIELDS = (
    'parents', 'part_of', 'develops_from', 'has_part',
    'derives_from', 'achieves_planned_objective', 'synonyms',
)


# ontology_terms.source in the catalog. The key is the term prefix or the file key.
# NTR terms are defined in ntr_terms.py, so their source is NTR.
CATALOG_SOURCE = {
    'bao': 'BAO',
    'chebi': 'CHEBI',
    'cl': 'CL',
    'clo': 'CLO',
    'doid': 'DOID',
    'efo': 'EFO',
    'encode': 'ENCODE',
    'go': 'GO',
    'hp': 'HPO',
    'hpo': 'HPO',
    'mondo': 'MONDO',
    'ncit': 'NCIT',
    'ntr': 'NTR',
    'oba': 'OBA',
    'obi': 'OBI',
    'oncotree': 'Oncotree',
    'ordo': 'ORPHANET',
    'orphanet': 'ORPHANET',
    'pcl': 'PCL',
    'uberon': 'UBERON',
    'vario': 'VARIO',
    'xco': 'XCO',
}


def term_source(term_id, ontology_key=None):
    """Catalog source for this term. HP is HPO and NTR is NTR. An unknown prefix uses the file."""
    prefix = term_id.split(':', 1)[0] if ':' in term_id else ''
    source = CATALOG_SOURCE.get(prefix.lower())
    if source:
        return source
    if ontology_key:
        return CATALOG_SOURCE.get(ontology_key.lower())
    return None


def term_authority(term_id):
    if ':' not in term_id:
        return None
    return METADATA_AUTHORITY.get(term_id.split(':', 1)[0])


def ensure_term(terms, term_id, uri=None, ontology_key=None):
    """Record the term. The namespace authority replaces a uri from another IRI."""
    term = terms.setdefault(term_id, {})
    source = term_source(term_id, ontology_key)
    if source and 'source' not in term:
        term['source'] = source
    if not uri:
        return term_id
    if term_authority(term_id) == ontology_key and term.get('uri') not in (None, uri):
        for field in EDGE_FIELDS:
            term.pop(field, None)
        term['is_obsolete'] = False
        term['uri'] = uri
    elif not term.get('uri'):
        term['uri'] = uri
    return term_id


def uses_term_uri(terms, term_id, node):
    """True when node is the IRI stored for this term."""
    iri = node_text(node)
    return bool(iri) and iri == terms[term_id].get('uri')


def append_term_id(terms, term_id, field, node):
    terms[term_id][field] = terms[term_id].get(field, []) + [getTermId(node)]


def add_synonyms(terms, term_id, data, subject):
    synonyms = data.getSynonyms(subject)
    if synonyms:
        terms[term_id]['synonyms'] = list(set(terms[term_id].get('synonyms', []) + synonyms))


ON_PROPERTY = N(OWL + 'onProperty')
PART_OF = N(OBO + 'BFO_0000050')
DEVELOPS_FROM = N(OBO + 'RO_0002202')
HUMAN_TAXON = N(OBO + 'NCBITaxon_9606')
HAS_PART = N(OBO + 'BFO_0000051')
DERIVES_FROM = N(OBO + 'RO_0001000')
ACHIEVES_PLANNED_OBJECTIVE = N(OBO + 'OBI_0000417')

# Named fillers of these restrictions are stored under the field name.
RESTRICTION_FIELDS = {
    PART_OF: 'part_of',
    DEVELOPS_FROM: 'develops_from',
    HAS_PART: 'has_part',
    ACHIEVES_PLANNED_OBJECTIVE: 'achieves_planned_objective',
}


def add_named_fillers(terms, term_id, data, restriction, field):
    for filler in data.objects(restriction, SOME_VALUES_FROM):
        if not is_blank(filler):
            append_term_id(terms, term_id, field, filler)


def add_derives_from(terms, term_id, data, restriction):
    """Named derives_from fillers.

    A named filler is stored as itself. A blank filler is an intersection list.
    Each named rdf:first member is stored. The rdf:rest member is not stored
    directly: its rdf:first is a restriction, and that restriction's filler is
    one more intersection, walked by add_intersection_members. There, each
    named first member is stored, and the following named rest member is
    stored once for every named first member.
    """
    for filler in data.objects(restriction, SOME_VALUES_FROM):
        if not is_blank(filler):
            append_term_id(terms, term_id, 'derives_from', filler)
            continue
        for intersection in data.objects(filler, INTERSECTION_OF):
            for first in data.objects(intersection, RDF_FIRST):
                if not is_blank(first):
                    append_term_id(terms, term_id, 'derives_from', first)
            for rest in data.objects(intersection, RDF_REST):
                for rest_first in data.objects(rest, RDF_FIRST):
                    for inner_filler in data.objects(rest_first, SOME_VALUES_FROM):
                        for inner_intersection in data.objects(inner_filler, INTERSECTION_OF):
                            add_intersection_members(terms, term_id, data, inner_intersection)


def add_intersection_members(terms, term_id, data, intersection):
    for member in data.objects(intersection, RDF_FIRST):
        if is_blank(member):
            continue
        append_term_id(terms, term_id, 'derives_from', member)
        for rest in data.objects(intersection, RDF_REST):
            for next_member in data.objects(rest, RDF_FIRST):
                if not is_blank(next_member):
                    append_term_id(terms, term_id, 'derives_from', next_member)


def add_restriction(terms, term_id, data, restriction):
    for _subject, _predicate, prop in data.triples(restriction, ON_PROPERTY, None):
        field = RESTRICTION_FIELDS.get(prop)
        if field:
            add_named_fillers(terms, term_id, data, restriction, field)
        elif prop == DERIVES_FROM:
            add_derives_from(terms, term_id, data, restriction)


def add_parents(terms, term_id, data, cls):
    for parent in data.get_classDirectSupers(cls, excludeBnodes=False):
        if is_blank(parent):
            add_restriction(terms, term_id, data, parent)
        else:
            append_term_id(terms, term_id, 'parents', parent)


def human_relation_field(data, collection):
    """part_of or develops_from when the second list member is a human restriction."""
    if len(collection) < 2:
        return None
    related = list(data.objects(collection[1]))
    if HUMAN_TAXON not in related:
        return None
    if PART_OF in related:
        return 'part_of'
    if DEVELOPS_FROM in related:
        return 'develops_from'
    return None


def add_human_taxon_relations(terms, data, blank, ontology_key):
    """Record each named superclass once for a human intersection on a blank class."""
    named_superclasses = [
        node for node in data.objects(blank, SUBCLASS) if not is_blank(node)
    ]
    if not named_superclasses:
        return
    for intersection in data.objects(blank, INTERSECTION_OF):
        collection = data.rdf_list(intersection)
        field = human_relation_field(data, collection)
        if field is None:
            continue
        term_id = ensure_term(
            terms, getTermId(collection[0]), node_text(collection[0]), ontology_key)
        apply_term_metadata(terms, term_id, data, collection[0], ontology_key)
        if not uses_term_uri(terms, term_id, collection[0]):
            continue
        for superclass in named_superclasses:
            append_term_id(terms, term_id, field, superclass)


def add_blank_human_taxon_relations(terms, data, ontology_key):
    """Named classes are the only classes. Walk blank intersections separately."""
    seen = set()
    for subject, _obj in data.subject_objects(SUBCLASS):
        if not is_blank(subject) or subject in seen:
            continue
        seen.add(subject)
        add_human_taxon_relations(terms, data, subject, ontology_key)


def add_class(terms, data, cls, ontology_key):
    term_id = ensure_term(terms, getTermId(cls), node_text(cls), ontology_key)
    apply_term_metadata(terms, term_id, data, cls, ontology_key)
    if not uses_term_uri(terms, term_id, cls):
        return
    add_parents(terms, term_id, data, cls)
    if can_set_metadata(term_id, ontology_key):
        add_synonyms(terms, term_id, data, cls)


def add_file_terms(terms, ontology_key, path):
    print("Processing file from:", path)
    data = Inspector(path)
    for cls in data.allclasses:
        add_class(terms, data, cls, ontology_key)
    add_blank_human_taxon_relations(terms, data, ontology_key)


def ontology_keys():
    """Non-catalog ontologies in asset order. CLO is loaded with the others."""
    return [
        key
        for key in ONTOLOGY_ASSET_DICT
        if not is_catalog_only(key)
    ]


def assign_relation_sets(terms):
    for term in terms.values():
        related = set(term.get('parents', [])) | set(term.get('part_of', [])) | set(
            term.get('derives_from', [])) | set(term.get('achieves_planned_objective', []))
        term['data'] = list(related)
        term['data_with_develops_from'] = list(related | set(term.get('develops_from', [])))


SLIM_KEYS = ['systems', 'organs', 'cells', 'assay', 'category', 'objectives', 'types']


def assign_closures_and_slims(terms):
    for term_id, term in terms.items():
        term['closure'] = getAncestors(term['data'], terms, 'data')
        term['closure_with_develops_from'] = getAncestors(
            term['data_with_develops_from'], terms, 'data_with_develops_from')
        term['closure'].append(term_id)
        term['closure_with_develops_from'].append(term_id)

        for key in SLIM_KEYS:
            value = getBaseSlims(term_id, key, term['closure'])
            if value:
                term[key] = value
        developmental = getBaseSlims(term_id, 'developmental', term['closure_with_develops_from'])
        if developmental:
            term['developmental'] = developmental


STRUCTURAL_KEYS = [
    'closure', 'parents', 'develops_from', 'has_part', 'achieves_planned_objective',
    'data', 'data_with_develops_from', 'part_of', 'derives_from',
]


def assign_ancestor_names(terms):
    for term in terms.values():
        for key in STRUCTURAL_KEYS:
            term.pop(key, None)
        ancestors = []
        for term_id in term['closure_with_develops_from']:
            label = terms[term_id].get('name', '')
            if label:
                ancestors.append(label)
        if ancestors:
            term['ancestors'] = list(set(ancestors))
        term.pop('closure_with_develops_from', None)


def add_ntr_terms(terms):
    terms.update(ntr_assays)
    terms.update(ntr_biosamples)
    for term_id, term in terms.items():
        term.setdefault('is_obsolete', False)
        source = term_source(term_id)
        if source:
            term.setdefault('source', source)


def write_ontology_json(terms):
    today = date.today().strftime('%Y-%m-%d')
    file_name = 'ontology-' + today + '.json'
    with open(file_name, 'w') as outfile:
        json.dump(terms, outfile)
    print('Ontology json file is generated:', file_name)


def main(argv=None):
    args = parse_args(argv)
    files = [
        (ontology_key, get_local_ontology_path(ontology_key, force=args.force_download))
        for ontology_key in ontology_keys()
    ]

    print("Generating ontology file...")
    terms = {}
    for ontology_key, path in files:
        add_file_terms(terms, ontology_key, path)
    assign_relation_sets(terms)
    assign_closures_and_slims(terms)
    assign_ancestor_names(terms)
    drop_terms_without_name(terms)
    add_ntr_terms(terms)
    write_ontology_json(terms)


if __name__ == '__main__':
    main()
