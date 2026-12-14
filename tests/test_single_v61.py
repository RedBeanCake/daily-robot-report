from unittest import TestCase
from dataclasses import replace
import json

from test_paper_l2_analysis import synthetic_document, target
from test_paper_l2_content import ARCHIVE_ABSTRACT, EXAMPLE
from paper_l2_analysis import prepare_l2
from scripts.protocol61 import inspect, VALIDATOR, SCHEMA, V3
from scripts.retrospective61 import compare, read, tier


class Protocol61Tests(TestCase):
    def setUp(self):
        t=target('2612.11656')
        self.request=prepare_l2(synthetic_document(t),t,protocol=V3,archive_abstract=ARCHIVE_ABSTRACT)
        self.data=json.loads(EXAMPLE.read_bytes())
        a=self.data['analysis']
        self.data['limitations']=a['limitations']
        self.data['analysis']=dict(problem=a['challenge'], idea=[a['core_idea']], methods=a['methods'],
            training=a['training_set'], results=a['results'], inspiration=a['inspiration'])
        self.data.pop('missing_information')

    def parse(self):
        return inspect(json.dumps(self.data),self.request)

    def test_valid(self):
        VALIDATOR.check_schema(SCHEMA)
        x=self.parse()
        self.assertEqual(x['content_status'],'complete')
        self.assertEqual(x['response'],self.data)

    def test_unknown_and_explicit_gap(self):
        self.data['analysis']['training']=[]
        self.assertEqual(self.parse()['content_status'],'partial')
        self.data['missing_information']={'training':{'status':'not_applicable','reason':'非训练类研究'}}
        self.assertEqual(self.parse()['content_status'],'complete')

    def test_duplicate_and_nonfinite(self):
        for answer in ['{"a":1,"a":2}', '{"a":NaN}']:
            self.assertEqual(inspect(answer,self.request)['content_status'],'unusable')

    def test_invalid_ids(self):
        self.data['analysis']['idea'][0]['block_ids']=['b987654']
        x=self.parse()
        self.assertFalse(x['references_valid'])
        self.assertNotIn('response',x)

    def test_partial(self):
        del self.data['analysis']['idea']
        self.data['reassessment']['inspiration']['score']=False
        x=self.parse()
        self.assertGreaterEqual(len(x['diagnostics']),2)
        self.assertFalse(x['reassessment_valid'])
        self.assertEqual(x['content_status'],'partial')
        self.assertEqual(x['response']['analysis']['results'],self.data['analysis']['results'])

    def test_binding(self):
        with self.assertRaises(ValueError):
            inspect('{}',replace(self.request,source_sha256='0'*64))

    def test_simulation(self):
        self.assertEqual([tier(*q) for q in [(5,4),(4,5),(3,5),(4,4),(3,4)]],[3,3,2,2,1])
        rows=compare(list(read()))
        self.assertEqual(len(rows),145)
        self.assertEqual(sum(x['rank'] is None for x in rows),2)
        self.assertEqual(sum(x['tier']==3 for x in rows),99)
