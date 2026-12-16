"""Shared ontology source config and local cache path helpers."""

import os


def get_ontology_files_dir():
    """Return repo-root ontology_files/ (works when installed in site-packages)."""
    for start in (os.getcwd(), os.path.dirname(__file__)):
        path = os.path.abspath(start)
        while True:
            if os.path.isfile(os.path.join(path, 'setup.py')):
                return os.path.join(path, 'ontology_files')
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent

    return os.path.join(os.getcwd(), 'ontology_files')


def get_igvf_portal_ontology_files_dir():
    """Return repo-root ontology_files_from_igvf_portal/ cache directory."""
    repo_root = os.path.dirname(get_ontology_files_dir())
    return os.path.join(repo_root, 'ontology_files_from_igvf_portal')


ONTOLOGY_ASSET_DICT = {
    'uberon': {
        'local_file_name': 'uberon.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/uberon.owl',
        'ols_id': 'uberon',
        'file_set': 'IGVFDS2035XPMB',
    },
    'cl': {
        'local_file_name': 'cl.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/cl.owl',
        'ols_id': 'cl',
        'file_set': 'IGVFDS2588RYXK',
    },
    'efo': {
        'local_file_name': 'efo.owl',
        'file_format': 'owl',
        'uri': 'http://www.ebi.ac.uk/efo/efo.owl',
        'ols_id': 'efo',
        'file_set': 'IGVFDS6003FOMG',
    },
    'mondo': {
        'local_file_name': 'mondo.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/mondo.owl',
        'ols_id': 'mondo',
        'file_set': 'IGVFDS7295JLJQ',
    },
    'oba': {
        'local_file_name': 'oba.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/oba.owl',
        'ols_id': 'oba',
        'file_set': 'IGVFDS0967KVGP',
    },
    'obi': {
        'local_file_name': 'obi.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/obi.owl',
        'ols_id': 'obi',
        'file_set': 'IGVFDS2602QLHH',
    },
    'clo': {
        'local_file_name': 'clo.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/clo.owl',
        'ols_id': 'clo',
        'file_set': 'IGVFDS7562BUEW',
    },
    'doid': {
        'local_file_name': 'doid.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/doid.owl',
        'ols_id': 'doid',
        'file_set': 'IGVFDS0076IZRZ',
    },
    'hp': {
        'local_file_name': 'hp.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/hp.owl',
        'ols_id': 'hp',
        'file_set': 'IGVFDS5350TOZO',
    },
    'ncit': {
        'local_file_name': 'ncit.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/ncit.owl',
        'ols_id': 'ncit',
        'file_set': 'IGVFDS6069UIHS',
    },
    'pcl': {
        'local_file_name': 'pcl.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/pcl.owl',
        'ols_id': 'pcl',
        'file_set': 'IGVFDS4687SYMS',
    },
    'go': {
        'local_file_name': 'go.owl',
        'file_format': 'owl',
        'uri': 'https://purl.obolibrary.org/obo/go.owl',
        'ols_id': 'go',
        'file_set': 'IGVFDS9239KXAX',
    },
    'bao': {
        # Complete BAO OWL; not on OBO PURL. OLS id is "bao".
        # Official host often times out for scripted downloads; use GitHub mirror.
        'local_file_name': 'bao_complete.owl',
        'file_format': 'owl',
        'uri': 'https://www.bioassayontology.org/bao/bao_complete.owl',
        'download_uri': 'https://raw.githubusercontent.com/BioAssayOntology/BAO/master/bao_complete.owl',
        'ols_id': 'bao',
        'file_set': 'IGVFDS4680UUQJ',
    },
    'xco': {
        # Experimental Condition Ontology (RGD). PURL redirects to RGD download.
        'local_file_name': 'xco.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/xco.owl',
        'ols_id': 'xco',
        'file_set': 'IGVFDS9871AXMU',
    },
    'chebi': {
        # Full OWL ~826MB; download official .owl.gz (~66MB) instead.
        'local_file_name': 'chebi.owl',
        'file_format': 'owl',
        'uri': 'http://purl.obolibrary.org/obo/chebi.owl',
        'download_uri': 'http://purl.obolibrary.org/obo/chebi.owl.gz',
        'ols_id': 'chebi',
        'file_set': 'IGVFDS0762GKJU',
        'catalog_only': True,
    },
    'vario': {
        # OLS loads this RDF/XML release. The OBO PURL serves an older
        # functional-syntax file, which is not the file OLS uses.
        'local_file_name': 'vario.xml',
        'file_format': 'xml',
        'uri': 'https://variationontology.org/vario_download/VariO109.xml',
        'download_uri': 'https://variationontology.org/vario_download/VariO109.xml',
        'ols_id': 'vario',
        'file_set': 'IGVFDS3622SSGR',
        'catalog_only': True,
    },
    'orphanet': {
        # ORDO; OLS ontology id is "ordo".
        'local_file_name': 'ordo_orphanet.owl',
        'file_format': 'owl',
        'uri': 'https://www.orphadata.com/data/ontologies/ordo/last_version/ordo_orphanet.owl',
        'ols_id': 'ordo',
        'file_set': 'IGVFDS9088SLTK',
        'catalog_only': True,
    },
    'cellosaurus': {
        # No OWL release; ExPASy publishes OBO. Not in OLS.
        'local_file_name': 'cellosaurus.obo',
        'file_format': 'obo',
        'uri': 'https://ftp.expasy.org/databases/cellosaurus/cellosaurus.obo',
        'ols_id': None,
        'file_set': 'IGVFDS3922HDSH',
        'catalog_only': True,
    },
    'oncotree': {
        # Flat JSON list of tumor types. Not in OLS.
        'local_file_name': 'oncotree.json',
        'file_format': 'tar',
        'uri': 'https://oncotree.mskcc.org/api/tumorTypes?version=oncotree_latest_stable',
        'ols_id': None,
        'file_set': 'IGVFDS0171BVBY',
        'catalog_only': True,
    },
}


# Term prefixes that must take name/definition only from their own ontology file.
# Only includes ontologies loaded by generate_ontology (not catalog_only).
METADATA_AUTHORITY = {
    'UBERON': 'uberon',
    'CL': 'cl',
    'EFO': 'efo',
    'MONDO': 'mondo',
    'OBA': 'oba',
    'OBI': 'obi',
    'CLO': 'clo',
    'DOID': 'doid',
    'HP': 'hp',
    'NCIT': 'ncit',
    'PCL': 'pcl',
    'GO': 'go',
    'BAO': 'bao',
    'XCO': 'xco',
}


def get_ols_ontology_id(ontology_key: str):
    """Return OLS ontology id for ontology_key, or None if not in OLS."""
    return ONTOLOGY_ASSET_DICT[ontology_key].get('ols_id')


def is_catalog_only(ontology_key: str) -> bool:
    """True if the ontology is downloaded/cataloged but not used in generation."""
    return bool(ONTOLOGY_ASSET_DICT[ontology_key].get('catalog_only'))


def generation_ontology_keys():
    """Non-catalog ontology keys, in ONTOLOGY_ASSET_DICT order."""
    return [
        key
        for key in ONTOLOGY_ASSET_DICT
        if not is_catalog_only(key)
    ]
