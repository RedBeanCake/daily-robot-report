from dataclasses import replace
from unittest import TestCase

from research_insights.discovery import discover
from research_insights.facets import features, normalize
from research_insights.memory import Paper


def sample(phrase='Subsurface Echo Tomography', offset=0):
    return [
        Paper(str(offset + 1), 1, f'{phrase} for Cavities',
              f'Conventional scans can be costly. We propose {phrase} to locate buried cavities.'),
        Paper(str(offset + 2), 1, f'Rapid {phrase.replace(" ", "-")}',
              f'We present a faster {phrase.lower()} algorithm with 2.5 ms scans.'),
        Paper(str(offset + 3), 1, 'Mapping Deep Cavities',
              f'We evaluate {phrase} across sites, e.g. Arctic and desert soils. Tests follow.'),
    ]


def run(papers):
    return discover({p.id: p for p in papers}, {p.id: features(p) for p in papers})


class DiscoveryTests(TestCase):
    def test_unseen_vocabulary_without_settings_or_assigned_labels(self):
        papers = sample()
        self.assertTrue(all(not features(p)['settings'] for p in papers))
        topics = run(papers)
        self.assertEqual(topics, run(papers[::-1]))
        topic, = topics
        self.assertEqual(topic['id'], 'subsurface-echo-tomography')
        self.assertEqual(topic['support'], 3)
        self.assertIn(topic['title'], papers[0].title)
        self.assertIn('evaluate', topic['reason'])
        for example, p in zip(topic['examples'], papers, strict=True):
            self.assertEqual(example['id'], p.id)
            self.assertIn(example['quote'], p.abstract)
            self.assertIn(normalize(topic['title']), normalize(example['quote']))
        self.assertEqual(topic['examples'][2]['quote'],
                         'We evaluate Subsurface Echo Tomography across sites, e.g. Arctic and desert soils.')

    def test_abstain_without_two_title_anchors_or_three_distinct_quotes(self):
        a, b, c = sample()
        self.assertEqual(run([]), [])
        self.assertEqual(run([a, b, b]), [])
        self.assertEqual(run([a, replace(b, title='No shared terms'), c]), [])
        self.assertEqual(run([a, b, replace(c, abstract=b.abstract)]), [])
        self.assertEqual(run(sample('Vision Language Action Models')), [])
        self.assertEqual(run(sample('End to End')), [])

    def test_never_promote_unverified_background_or_negated_sentences(self):
        a, b, c = sample()
        for abstract in ('', c.abstract.split('soils')[0],
                         'Prior work uses Subsurface Echo Tomography for scans.',
                         'We map cavities without Subsurface Echo Tomography.',
                         'We compare against a Subsurface Echo Tomography baseline.',
                         'We measure subsurface echo. Tomography reveals different layers.',
                         'We study the subsurface echo, tomography and other methods.'):
            with self.subTest(abstract=abstract):
                self.assertEqual(run([a, b, replace(c, abstract=abstract, brief=c.abstract)]), [])

    def test_routed_missing_and_superseded_papers_do_not_contribute(self):
        papers = {p.id: p for p in sample()}
        facts = {k: features(p) for k, p in papers.items()}
        facts['3']['routes'] = ['covered']
        self.assertEqual(discover(papers, facts), [])
        del facts['3']
        self.assertEqual(discover(papers, facts), [])
        papers['3'] = replace(papers['3'], version=2, abstract='')
        self.assertEqual(run(papers.values()), [])

    def test_limit_and_topic_identity(self):
        rows = [p for i, word in enumerate('stone shale sand ice glass rock peat'.split())
                for p in sample(f'{word} acoustic echo mapping', i * 3)]
        results = run(rows)
        self.assertEqual(len(results), 6)
        self.assertEqual(len({e['id'] for topic in results for e in topic['examples']}), 18)
        self.assertEqual(len({topic['id'] for topic in results}), 6)
        self.assertEqual(run(rows[:3])[0]['id'], 'stone-acoustic-echo-mapping')
