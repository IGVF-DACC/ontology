"""Read an OWL file and answer class, label, and definition queries."""

import collections
import gzip

import pyoxigraph as ox

RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
RDFS = 'http://www.w3.org/2000/01/rdf-schema#'
OWL = 'http://www.w3.org/2002/07/owl#'
SKOS = 'http://www.w3.org/2004/02/skos/core#'
OBO = 'http://purl.obolibrary.org/obo/'
OBO_OWL = 'http://www.geneontology.org/formats/oboInOwl#'
XSD = 'http://www.w3.org/2001/XMLSchema#'


def N(iri):
    return ox.NamedNode(iri)


TYPE = N(RDF + 'type')
RDF_FIRST = N(RDF + 'first')
RDF_REST = N(RDF + 'rest')
RDF_NIL = N(RDF + 'nil')
LABEL = N(RDFS + 'label')
SUBCLASS = N(RDFS + 'subClassOf')
OWL_THING = N(OWL + 'Thing')
OWL_DEPRECATED = N(OWL + 'deprecated')
SOME_VALUES_FROM = N(OWL + 'someValuesFrom')
ALL_VALUES_FROM = N(OWL + 'allValuesFrom')
INTERSECTION_OF = N(OWL + 'intersectionOf')
UNION_OF = N(OWL + 'unionOf')
EQUIVALENT_CLASS = N(OWL + 'equivalentClass')
DISJOINT_WITH = N(OWL + 'disjointWith')
CLASS_TYPES = {N(OWL + 'Class'), N(RDFS + 'Class'), N(SKOS + 'Concept')}
DATATYPE = RDFS + 'Datatype'
USED_SUBJECT_AND_OBJECT = {SUBCLASS, EQUIVALENT_CLASS, DISJOINT_WITH}
USED_OBJECT = {SOME_VALUES_FROM, ALL_VALUES_FROM}
LIST_HEADS = {INTERSECTION_OF, UNION_OF}
NOT_A_REAL_CLASS = {OWL + 'Thing', OWL + 'Nothing', RDFS + 'Literal', RDFS + 'Resource'}

ALTERNATIVE_TERM = N(OBO + 'IAO_0000118')
HAS_EXACT_SYNONYM = N(OBO_OWL + 'hasExactSynonym')
OBOINOWL_DEPRECATED = N(OBO_OWL + 'deprecated')
OBOINOWL_OBSOLETE_CLASS = N(OBO_OWL + 'ObsoleteClass')

# OLS shows one heading per property. The heading is Definition for IAO:0000115
# and for a property whose local name is "definition". Dublin Core description
# properties are Description. rdfs:comment is the portal comments list.
IAO_DEFINITION = OBO + 'IAO_0000115'
EFO_DEFINITION = 'http://www.ebi.ac.uk/efo/definition'
DC_DESCRIPTION = 'http://purl.org/dc/elements/1.1/description'
DCTERMS_DESCRIPTION = 'http://purl.org/dc/terms/description'
COMMENT_IRI = RDFS + 'comment'
DEFINITION_FIELD = {
    IAO_DEFINITION: 'definition',
    EFO_DEFINITION: 'definition',
    DC_DESCRIPTION: 'description',
    DCTERMS_DESCRIPTION: 'description',
    COMMENT_IRI: 'comments',
}
# EFO and BAO replace the default list. Other loaded files leave it empty, so
# OLS uses these four, in IRI order.
EFO_DEFINITION_PROPERTIES = [IAO_DEFINITION, EFO_DEFINITION]
DEFAULT_DEFINITION_PROPERTIES = [
    IAO_DEFINITION,
    DC_DESCRIPTION,
    DCTERMS_DESCRIPTION,
    COMMENT_IRI,
]
DEFINITION_PREDICATES = {N(iri) for iri in DEFINITION_FIELD}

def is_blank(node):
    return isinstance(node, ox.BlankNode)


def node_text(node):
    """Lexical value of a named node or literal. Blank nodes use their local id."""
    if isinstance(node, (ox.NamedNode, ox.Literal, ox.BlankNode)):
        return node.value
    return '' if node is None else str(node)


def ignorable(iri):
    """Built-in OWL/RDFS terms and XSD datatypes are not classes."""
    return iri in NOT_A_REAL_CLASS or iri.startswith(XSD)


class Inspector(object):
    """Load one OWL file and answer questions about its classes.

    The file is RDF/XML, plain or gzipped. After loading, ``allclasses`` holds
    each named class. Callers then read a class's label, definition, comments,
    synonyms, parents, and obsolete flag.
    """

    def __init__(self, uri):
        super(Inspector, self).__init__()
        self.source_path = uri
        self.store = ox.Store()
        # File order. The store index does not preserve it, and OLS uses it for
        # labels and definition-source properties.
        self._labels = collections.defaultdict(list)
        self._definition_literals = collections.defaultdict(lambda: collections.defaultdict(list))
        opener = gzip.open if str(uri).endswith('.gz') else open
        with opener(uri, 'rb') as handle:
            self.store.bulk_extend(self._recording_quads(handle))
        self.allclasses = self.__getAllClasses()

    def _recording_quads(self, handle):
        for quad in ox.parse(handle, format=ox.RdfFormat.RDF_XML):
            self._record_literal(quad)
            yield quad

    def _record_literal(self, quad):
        if quad.predicate != LABEL and quad.predicate not in DEFINITION_PREDICATES:
            return
        if not isinstance(quad.subject, ox.NamedNode) or not isinstance(quad.object, ox.Literal):
            return
        record = (quad.object.value, quad.object.language or '')
        if quad.predicate == LABEL:
            self._labels[quad.subject.value].append(record)
        else:
            self._definition_literals[quad.subject.value][quad.predicate.value].append(record)

    def definition_fields(self, subject, ontology_key):
        """OLS heading to text for this class IRI. An empty heading is omitted."""
        by_property = self._definition_literals.get(node_text(subject), {})
        records = []
        for iri in definition_properties(ontology_key):
            field = DEFINITION_FIELD[iri]
            for text, lang in by_property.get(iri, []):
                records.append((text, lang, field))
        grouped = collections.defaultdict(list)
        for text, field in prefer_field_literals(records):
            grouped[field].append(text)
        fields = {}
        for field, texts in grouped.items():
            if not texts:
                continue
            # The portal comments property is an array. definition and
            # description stay one string.
            if field == 'comments':
                fields[field] = texts
            else:
                fields[field] = ' '.join(texts)
        return fields

    def preferred_label(self, subject):
        """English rdfs:label, otherwise an untagged one. The first in the file wins."""
        if not isinstance(subject, ox.NamedNode):
            return ''
        chosen = prefer_literals(self._labels.get(subject.value, []))
        return chosen[0] if chosen else ''

    def objects(self, subject, predicate=None):
        for quad in self.store.quads_for_pattern(subject, predicate, None):
            yield quad.object

    def triples(self, subject, predicate, obj):
        for quad in self.store.quads_for_pattern(subject, predicate, obj):
            yield quad.subject, quad.predicate, quad.object

    def subject_objects(self, predicate):
        for quad in self.store.quads_for_pattern(None, predicate, None):
            yield quad.subject, quad.object

    def value(self, subject, predicate, default=''):
        for obj in self.objects(subject, predicate):
            return obj
        return default

    def rdf_list(self, head):
        """Members of an rdf:first / rdf:rest list, in order."""
        items = []
        seen = set()
        while head is not None and head != RDF_NIL and head not in seen:
            seen.add(head)
            item = None
            nxt = None
            for obj in self.objects(head, RDF_FIRST):
                item = obj
                break
            for obj in self.objects(head, RDF_REST):
                nxt = obj
                break
            if item is not None:
                items.append(item)
            head = nxt
        return items

    def is_obsolete(self, subject):
        # Check for owl:deprecated true or oboInOwl:deprecated true
        for predicate in (OWL_DEPRECATED, OBOINOWL_DEPRECATED):
            for obj in self.objects(subject, predicate):
                if node_text(obj).lower() == 'true':
                    return True

        # Check if class is a subclass of oboInOwl:ObsoleteClass
        for _subject, _predicate, _obj in self.triples(subject, SUBCLASS, OBOINOWL_OBSOLETE_CLASS):
            return True

        # Check if the label starts with "obsolete:"
        for label in self.objects(subject, LABEL):
            if node_text(label).lower().startswith('obsolete:'):
                return True

        return False

    def __getAllClasses(self):
        # One pass over the store. A class is typed owl:Class, rdfs:Class, or
        # skos:Concept, or it is used as a class and is not a built-in or an rdfs:Datatype.
        declared = set()
        types = collections.defaultdict(set)
        used = set()
        first = {}
        rest = {}
        heads = []
        for quad in self.store:
            subject = quad.subject
            predicate = quad.predicate
            obj = quad.object
            subject_named = isinstance(subject, ox.NamedNode)
            object_named = isinstance(obj, ox.NamedNode)
            if predicate == TYPE and subject_named and object_named:
                types[subject.value].add(obj.value)
                if obj in CLASS_TYPES:
                    declared.add(subject.value)
            elif predicate == RDF_FIRST:
                first[subject] = obj
            elif predicate == RDF_REST:
                rest[subject] = obj
            if predicate in USED_SUBJECT_AND_OBJECT:
                if subject_named:
                    used.add(subject.value)
                if object_named:
                    used.add(obj.value)
            elif predicate in USED_OBJECT and object_named:
                used.add(obj.value)
            elif predicate in LIST_HEADS:
                heads.append(obj)
        for head in heads:
            seen = set()
            while head is not None and head != RDF_NIL and head not in seen:
                seen.add(head)
                member = first.get(head)
                if isinstance(member, ox.NamedNode):
                    used.add(member.value)
                head = rest.get(head)
        iris = set(declared)
        for iri, type_iris in types.items():
            if DATATYPE in type_iris:
                iris.discard(iri)
        for iri in used:
            if ignorable(iri) or DATATYPE in types.get(iri, ()):
                continue
            iris.add(iri)
        return sort_uri_list_by_name([N(iri) for iri in iris])

    # methods for getting ancestores and descendants of classes: by default, we do not include blank nodes
    def get_classDirectSupers(self, aClass, excludeBnodes=True):
        parents = set()
        for obj in self.objects(aClass, SUBCLASS):
            if obj != OWL_THING:
                if excludeBnodes:
                    if not is_blank(obj):
                        parents.add(obj)
                else:
                    parents.add(obj)
        return list(parents)

    def getSynonyms(self, anEntity):

        synonyms = []
        # Uberon synonyms and EFO synonyms
        for obj in self.objects(anEntity, HAS_EXACT_SYNONYM):
            synonyms += [node_text(obj)]
        # OBO synonyms
        for obj in self.objects(anEntity, ALTERNATIVE_TERM):
            synonyms += [node_text(obj)]
        return list(set(synonyms))


def sort_uri_list_by_name(uri_list):

    def get_last_bit(uri_string):
        if '#' in uri_string:
            x = uri_string.split('#')[1]
        else:
            x = uri_string.split('/')[-1]
        return x

    return sorted(uri_list, key=lambda uri: get_last_bit(node_text(uri)))


def definition_properties(ontology_key):
    """Definition-source properties OLS uses for this ontology, in visit order."""
    if ontology_key in ('efo', 'bao'):
        return EFO_DEFINITION_PROPERTIES
    return DEFAULT_DEFINITION_PROPERTIES


def prefer_literals(records):
    """Literals in file order. Prefer xml:lang en, then no language tag."""
    english = [text for text, lang in records if lang.lower() == 'en']
    if english:
        return english
    untagged = [text for text, lang in records if lang == '']
    if untagged:
        return untagged
    return [text for text, _lang in records]


def prefer_field_literals(records):
    """Same language choice as prefer_literals, across every definition property."""
    english = [(text, field) for text, lang, field in records if lang.lower() == 'en']
    if english:
        return english
    untagged = [(text, field) for text, lang, field in records if lang == '']
    if untagged:
        return untagged
    return [(text, field) for text, _lang, field in records]

