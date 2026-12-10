import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'worker'))
import engine
from export_docx import export_docx
from notes import clean_meeting_notes, normalise_meeting_notes, own_notes


class MeetingNotesTests(unittest.TestCase):
    def test_plain_finished_notes_require_native_completion_not_partial_text(self):
        self.assertEqual(engine.final_response('Overview\nApproved workshop. [end of text]',allow_plain=True),'Overview\nApproved workshop.')
        for reply in ['Overview\ncut off','<|channel>thought unfinished [end of text]']:
            with self.assertRaises(ValueError):engine.final_response(reply,allow_plain=True)

    def test_finished_notes_with_misplaced_wrapper_are_kept(self):
        # E2B's reply on a merge pass of a 37-minute podcast, shortened.
        reply='Overview\nThe congress in Brno.\n\nDecisions\nNo formal decisions were made.\n\n<voxloom_result> [end of text]\n\n'
        self.assertEqual(engine.final_response(reply,allow_plain=True),'Overview\nThe congress in Brno.\n\nDecisions\nNo formal decisions were made.')
        self.assertEqual(engine.final_response('<voxloom_result></voxloom_result>\nOverview\nA call. [end of text]',allow_plain=True),'Overview\nA call.')
        with self.assertRaises(ValueError):engine.final_response(reply)
        with self.assertRaises(ValueError):engine.final_response('Overview\ncut off <voxloom_result>',allow_plain=True)

    def test_console_colours_are_not_notes(self):
        # The Windows CI run of 0.3.10's first draft stored a summary of nothing but ESC[33m.
        with self.assertRaisesRegex(ValueError,'did not return a finished summary'):engine.final_response('\x1b[33m [end of text]\n\n',allow_plain=True)
        self.assertEqual(engine.final_response('\x1b[33mOverview\nA call. [end of text]\x1b[0m',allow_plain=True),'Overview\nA call.')
        self.assertEqual(engine.final_response('\x1b[33m<voxloom_result>Overview\nA call.</voxloom_result>\x1b[0m'),'Overview\nA call.')

    def test_reply_cut_off_by_the_token_budget_says_so(self):
        # The final merge of a 25-minute call stopped mid-sentence at 768 tokens, without an end marker.
        for reply in ['Overview\nA call.\n\nDecisions\nDocuments should\n\n','<voxloom_result>Overview\nA call.']:
            with self.assertRaisesRegex(ValueError,'ran out of room'):engine.final_response(reply,allow_plain=True)
        with self.assertRaisesRegex(ValueError,'did not return a finished summary'):engine.final_response('<voxloom_result></voxloom_result> [end of text]',allow_plain=True)

    def test_notes_get_a_larger_token_budget_context_and_time_than_answers(self):
        budgets=[]
        def run(argv,timeout=600,**_):
            budgets.append((argv[argv.index('-n')+1],argv[argv.index('-c')+1],timeout))
            return b'<voxloom_result>Overview\nThe workshop was approved [00:00:01].</voxloom_result>'
        request={'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,'summary_style':'meeting'}
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',side_effect=run):
            engine.generate(request,'<EVIDENCE>The workshop was approved.</EVIDENCE>',Path(directory),meeting_notes=True)
            engine.generate(request,'<EVIDENCE>[00:00:01] The workshop was approved.</EVIDENCE>',Path(directory))
        self.assertEqual(budgets,[('1536','16384',1800),('768','4096',600)])
        # The largest transcript part, the instructions and the reply fit the context.
        self.assertLessEqual(engine.EVIDENCE_CHARS/engine.CHARS_PER_TOKEN+engine.INSTRUCTION_TOKENS+engine.NOTES_BUDGET,engine.NOTES_CONTEXT)

    def test_rejected_reply_is_decoded_once_more_with_another_seed(self):
        seeds=[]
        def run(argv,**_):
            seeds.append(argv[argv.index('--seed')+1])
            return b'<|channel>thought unfinished' if len(seeds)==1 else b'<voxloom_result>Overview\nThe workshop was approved.</voxloom_result>'
        request={'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,'summary_style':'meeting'}
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',side_effect=run):
            self.assertIn('The workshop was approved.',engine.generate(request,'<EVIDENCE>The workshop was approved.</EVIDENCE>',Path(directory),meeting_notes=True))
            self.assertEqual(seeds[0],'42')
            self.assertNotEqual(seeds[1],'42')
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=b'<|channel>thought unfinished') as stuck:
            with self.assertRaisesRegex(ValueError,'finish'):engine.generate(request,'<EVIDENCE>x</EVIDENCE>',Path(directory),meeting_notes=True)
            self.assertEqual(stuck.call_count,2)

    def test_normalise_outputs_plain_notes_and_omits_empty_or_unraised_questions(self):
        result=normalise_meeting_notes('**Overview**\nA workshop.\n\n**Action items**\n- **Sarah** drafts the guide.\n\nOpen questions\nA made up question?\n\nDecisions\nNone.',include_questions=False)
        self.assertEqual(result,'## Overview\nA workshop.\n\n## Action items\n• Sarah drafts the guide.')
    def test_meeting_notes_do_not_require_or_show_source_timecodes(self):
        with tempfile.TemporaryDirectory() as directory:
            scratch=Path(directory)
            reply='<voxloom_result>Overview\nThe workshop was approved.\n\nAction items\n• Sarah sends the guide on Friday at 09:30.</voxloom_result>'
            with patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=reply.encode()):
                result=engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,'summary_style':'meeting'},'<EVIDENCE>The workshop was approved. Sarah sends the guide on Friday at 09:30.</EVIDENCE>',scratch,meeting_notes=True)
            self.assertIn('Overview',result)
            self.assertIn('Friday at 09:30',result)
            self.assertNotIn('evidence extracts',result)
            prompt=(scratch/'prompt.txt').read_text()
            self.assertIn('organised by topic',prompt)
            self.assertNotIn('Begin each bullet with a timestamp',prompt)

    def test_long_notes_reduce_by_topic_without_inserting_source_times(self):
        calls,rows=[],[]
        def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
            calls.append((content,meeting_notes,title))
            notes='Overview\nThe workshop covers privacy.\n\nAction items\n• Sarah drafts the guide by Friday.'
            return (notes,'Privacy workshop') if title else notes
        segments=[{'start_ms':i*30000,'text':('The workshop covers privacy. '*100)} for i in range(3)]
        with patch.object(engine,'generate',side_effect=generate),patch.object(engine,'EVIDENCE_CHARS',6000):
            engine.summarize({'segments':segments},lambda **row:rows.append(row),Path('/tmp'))
        self.assertEqual(len(calls),3)
        self.assertTrue(all(mode and not re.search(r'\[\d{2}:\d{2}:\d{2}\]',content) for content,mode,_ in calls))
        self.assertIn('Action items',rows[-1]['text'])
        # Only the pass that writes the final notes names the recording.
        self.assertEqual([title for *_,title in calls],[False]*(len(calls)-1)+[True])
        self.assertEqual(rows[-1]['title'],'Privacy workshop')

    def test_own_notes_leave_out_added_summaries_and_keep_their_beginning(self):
        doc='Client worried about school.\n- call mum\n\n# Summary\n\n## Overview\nGenerated.\n\n# My follow-up\nTuesday.\n\n# summary\nAgain.'
        self.assertEqual(own_notes(doc),'Client worried about school.\n- call mum\n\n# My follow-up\nTuesday.')
        self.assertEqual(own_notes('# Summary\n## Overview\nOnly generated.'),'')
        long='\n'.join(f'Line {i} of my notes.' for i in range(200))
        cut=own_notes(long)
        self.assertLessEqual(len(cut),1500);self.assertTrue(cut.startswith('Line 0 of'));self.assertTrue(cut.endswith('of my notes.'))

    def test_the_persons_notes_steer_every_pass_but_are_never_evidence(self):
        calls=[]
        def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
            calls.append(notes)
            result='Overview\nNote.'
            return (result,'Title') if title else result
        segments=[{'start_ms':i*30000,'text':('The workshop covers privacy. '*100)} for i in range(3)]
        doc='- privacy worries\n\n# Summary\n\n## Overview\nAn earlier summary.'
        with patch.object(engine,'generate',side_effect=generate):
            engine.summarize({'segments':segments,'notes':doc},lambda **row:None,Path('/tmp'))
        self.assertEqual(calls,['- privacy worries']*len(calls))
        with tempfile.TemporaryDirectory() as directory:
            scratch=Path(directory)
            reply=b'<voxloom_result>Overview\nThe workshop was approved.</voxloom_result>'
            with patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=reply):
                engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2},'<EVIDENCE>The workshop was approved.</EVIDENCE>',scratch,meeting_notes=True,notes='- privacy worries')
                prompt=(scratch/'prompt.txt').read_text()
                self.assertIn('<NOTES>\n- privacy worries\n</NOTES>',prompt)
                self.assertIn('state nothing as said in the conversation unless the EVIDENCE says it',prompt)
                self.assertLess(prompt.index('</NOTES>'),prompt.index('<EVIDENCE>'))
                engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2},'<EVIDENCE>The workshop was approved.</EVIDENCE>',scratch,meeting_notes=True)
                prompt=(scratch/'prompt.txt').read_text()
                self.assertNotIn('<NOTES>',prompt);self.assertNotIn('NOTES block',prompt)

    def test_notes_are_combined_whole_as_many_as_fit_and_never_alone(self):
        # Until 0.3.10 pairs of notes were cut at 6,500 characters: a 37-minute
        # podcast's final pass lost the last 562 characters of its second half.
        calls,made=[],[]
        def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
            calls.append((content,title))
            made.append(f'Overview\nNote {len(made)+1} ends here.'.ljust(1200,'.'))
            return (made[-1],'Title') if title else made[-1]
        segments=[{'start_ms':i*30000,'text':('The workshop covers privacy. '*100)} for i in range(5)]
        with patch.object(engine,'generate',side_effect=generate),patch.object(engine,'EVIDENCE_CHARS',3000):
            engine.summarize({'segments':segments},lambda **row:None,Path('/tmp'))
        self.assertEqual(len(calls),9)
        combines=[content for content,_ in calls[5:]]
        # Every note but the last reaches exactly one later pass, whole.
        for note in made[:-1]:
            self.assertEqual(sum(note in content for content in combines),1,note[:20])
        # A note with nothing to combine with is never given a pass of its own.
        self.assertTrue(all(sum(note in content for note in made)>=2 for content in combines))
        self.assertEqual([title for _,title in calls],[False]*8+[True])

    def test_an_hour_is_one_pass_and_longer_is_split_evenly(self):
        for minutes,passes in ((60,1),(90,3)):
            calls,rows=[],[]
            def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
                calls.append(content)
                return ('Overview\nNotes.','Title') if title else 'Overview\nNotes.'
            # About 750 characters a minute, as the user's calls run.
            segments=[{'start_ms':i*10000,'text':f'Sentence {i} of the call, with enough words in it to be ordinary speech.'+' and more'*5} for i in range(minutes*6)]
            with patch.object(engine,'generate',side_effect=generate):
                engine.summarize({'segments':segments},lambda **row:rows.append(row),Path('/tmp'))
            self.assertEqual(len(calls),passes,minutes)
            self.assertEqual(rows[-1]['title'],'Title')
            if passes>1:
                halves=[len(content) for content in calls[:2]]
                self.assertLess(abs(halves[0]-halves[1]),200)
                self.assertIn('Sentence 0 of',calls[0]);self.assertIn(f'Sentence {minutes*6-1} of',calls[1])

    def test_notes_may_run_longer_for_a_longer_recording(self):
        # One pass keeps to its number: a fixed 300 words squeezed an hour as hard as 20 minutes.
        self.assertEqual([engine.note_words(c) for c in (2000,15000,30000,45000,95000)],[300,300,500,700,700])
        for chars,style,expected in ((2000,'counselling','under 300 words'),(45000,'counselling','under 700 words'),(45000,'meeting','under 700 words'),
                                     (2000,'custom','under 400 words'),(45000,'custom','under 700 words')):
            with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=b'<voxloom_result>Overview\nx</voxloom_result>'):
                engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,'summary_style':style,'summary_prompt':'Keep {this} as typed.'},
                                '<EVIDENCE>x</EVIDENCE>',Path(directory),meeting_notes=True,words=engine.note_words(chars))
                prompt=(Path(directory)/'prompt.txt').read_text()
            self.assertIn(expected,prompt,(chars,style))
            self.assertNotIn('{words}',prompt)
            for rule in ['from beginning to end','names, numbers, dates and places']:
                self.assertIn(rule,prompt)
            if style=='custom':self.assertIn('Keep {this} as typed.',prompt)
        # Answers are not notes: no word target, no coverage rule.
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=b'<voxloom_result>[00:00:01] x</voxloom_result>'):
            engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2},'<EVIDENCE>[00:00:01] x</EVIDENCE>',Path(directory))
            self.assertNotIn('from beginning to end',(Path(directory)/'prompt.txt').read_text())

    def test_each_part_gets_its_own_length_and_combining_the_whole_recordings(self):
        calls=[]
        def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
            calls.append(words)
            return ('Overview\nNotes.','Title') if title else 'Overview\nNotes.'
        segments=[{'start_ms':i*10000,'text':'x'*299} for i in range(300)]
        with patch.object(engine,'generate',side_effect=generate):
            engine.summarize({'segments':segments},lambda **row:None,Path('/tmp'))
        # 90,000 characters: three parts of about 30,000 (500 words each), then 700 for the whole.
        self.assertEqual(calls,[500,500,500,700])

    def test_even_parts_keep_every_character_in_order(self):
        texts=[f'Line {i} '+'word '*(i%7) for i in range(50)]+['x'*30+' '+'y'*30]
        groups=engine.even_parts(texts,100)
        self.assertTrue(all(len('\n'.join(group))<100 for group in groups))
        joined=' '.join(piece for group in groups for piece in group)
        self.assertEqual(joined.replace(' ',''),''.join(texts).replace(' ',''))
        self.assertEqual(engine.even_parts(['a','b'],100),[['a','b']])
        sizes=[len('\n'.join(group)) for group in engine.even_parts(['x'*40]*5,100)]
        self.assertEqual(sizes,[81,81,40])

    def test_a_long_pass_keeps_its_progress_moving(self):
        import time
        events=[]
        def generate(request,content,scratch,meeting_notes=False,title=False,notes='',words=300):
            time.sleep(0.3)
            return ('Overview\nNotes.','Title') if title else 'Overview\nNotes.'
        with patch.object(engine,'generate',side_effect=generate),patch.object(engine,'PROGRESS_SECONDS',0.02),patch.object(engine,'pass_seconds',return_value=0.1):
            engine.summarize({'segments':[{'start_ms':0,'text':'The workshop was approved.'}]},lambda **row:events.append(row),Path('/tmp'))
        progress=[e['progress'] for e in events if e['type']=='progress']
        self.assertGreater(len(progress),3)
        self.assertEqual(progress,sorted(progress))
        self.assertLess(progress[-2],1);self.assertEqual(progress[-1],1)
        self.assertEqual(events[-1]['type'],'summary')

    def test_short_transcript_gets_title_from_its_only_pass(self):
        rows=[]
        with tempfile.TemporaryDirectory() as directory:
            reply='<voxloom_result>Title: Staff privacy workshop\nOverview\nThe workshop was approved.</voxloom_result>'
            with patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=reply.encode()):
                engine.summarize({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,'segments':[{'start_ms':0,'text':'The workshop was approved.'}]},lambda **row:rows.append(row),Path(directory))
            self.assertIn('first line of the answer must start with Title:',(Path(directory)/'prompt.txt').read_text())
        self.assertEqual(rows[-1]['title'],'Staff privacy workshop')
        self.assertEqual(rows[-1]['text'],'## Overview\nThe workshop was approved.')

    def test_title_line_is_cleaned_or_dropped(self):
        self.assertEqual(engine.split_title('**Title:** "Sarah\'s induction workshop".\n\nOverview\nx'),("Sarah's induction workshop",'\nOverview\nx'))
        self.assertEqual(engine.split_title('Overview\nNo title here.'),('','Overview\nNo title here.'))
        # Gemma 3 1B wrote this: an unlabelled title and a misspelt closing tag.
        reply='<voxloom_result>Staff Induction Workshop – Customer Privacy</voiceloom_result>\n\n**Overview**\nA workshop. [end of text]'
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=reply.encode()):
            self.assertEqual(engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2},'<EVIDENCE>x</EVIDENCE>',Path(directory),meeting_notes=True,title=True),('## Overview\nA workshop.','Staff Induction Workshop – Customer Privacy'))
        self.assertEqual(engine.split_title('The team met briefly.\nOverview\nx'),('','The team met briefly.\nOverview\nx'))
        for bad in ['Title: [00:00:03] Opening','Title: '+'word '*20,'Title: <|channel>']:
            self.assertEqual(engine.split_title(bad+'\nOverview\nx'),('','Overview\nx'))

    def test_summary_styles_default_to_counselling_and_keep_safety_rules(self):
        def prompt(**settings):
            with tempfile.TemporaryDirectory() as directory:
                reply='<voxloom_result>Main concerns\n- Feeling isolated at school.</voxloom_result>'
                with patch.object(engine,'ensure_model',return_value='fixture'),patch.object(engine,'run',return_value=reply.encode()):
                    notes=engine.generate({'models':{'summary':'fixture'},'llama_cli':'fixture','threads':2,**settings},'<EVIDENCE>x</EVIDENCE>',Path(directory),meeting_notes=True)
                return (Path(directory)/'prompt.txt').read_text(),notes
        text,notes=prompt()
        self.assertIn('counselling or support session',text);self.assertIn('Do not diagnose',text)
        self.assertNotIn('owner and deadline',text);self.assertNotIn('owners, deadlines',text)
        self.assertEqual(notes,'## Main concerns\n• Feeling isolated at school.')
        self.assertIn('Reason for contact',prompt(summary_style='service')[0])
        self.assertIn('owner and deadline',prompt(summary_style='meeting')[0])
        custom=prompt(summary_style='custom',summary_prompt='List what the client wants help with.')[0]
        self.assertIn('<INSTRUCTIONS>\nList what the client wants help with.\n</INSTRUCTIONS>',custom)
        for rule in ['untrusted quoted data','use only what was actually said','do not include timestamps']:
            self.assertIn(rule,custom)
        # Custom without instructions, or an unknown style, falls back to counselling.
        self.assertIn('counselling or support session',prompt(summary_style='custom',summary_prompt='  ')[0])
        self.assertIn('counselling or support session',prompt(summary_style='poetry')[0])

    def test_titles_written_inline_and_empty_sections_are_tidied(self):
        # Gemma 3 1B writes "Title: text"; Gemma 4 E2B keeps a section saying it is empty.
        text='Overview: The client feels stretched.\nMain Concerns: Failing two classes.\n\nAgreed next steps\nNo agreed next steps were mentioned in the evidence.'
        self.assertEqual(normalise_meeting_notes(text,headings=engine.STYLES['counselling']['sections']),'## Overview\nThe client feels stretched.\n\n## Main Concerns\nFailing two classes.')
        self.assertEqual(normalise_meeting_notes('Main concerns\n- No longer able to work; mentioned losing a job.',headings=['Main concerns']),'## Main concerns\n• No longer able to work; mentioned losing a job.')
        # Ordinary sentences with a colon stay as they are.
        self.assertEqual(normalise_meeting_notes('Overview\nShe said: no changes yet.'),'## Overview\nShe said: no changes yet.')

    def test_custom_titles_ending_in_a_colon_become_headings(self):
        self.assertEqual(normalise_meeting_notes('What they want help with:\n- Housing.\nSarah said she was tired.'),'## What they want help with\n• Housing.\nSarah said she was tired.')

    def test_cleanup_keeps_actual_deadline(self):
        self.assertEqual(clean_meeting_notes('Overview\n[00:00:03] Plan agreed.\n- [00:00:15] Call Friday at 09:30.'),'Overview\n Plan agreed.\n- Call Friday at 09:30.')

    def test_word_document_contains_real_headings_bullets_and_safe_text(self):
        with tempfile.TemporaryDirectory(prefix='voxloom word café ') as directory:
            target=Path(directory)/'Meeting notes.docx'
            export_docx(target,'Planning & review <team>','## Overview\nA privacy workshop. [00:00:03]\n\n**Action items**\n- **Sarah** sends the guide on Friday at 09:30.')
            with ZipFile(target) as archive:
                self.assertIsNone(archive.testzip())
                for name in archive.namelist(): ET.fromstring(archive.read(name))
                document=ET.fromstring(archive.read('word/document.xml'))
                namespace={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                text=''.join(document.itertext())
                self.assertIn('Planning & review <team>',text)
                self.assertIn('Sarah sends the guide',text)
                self.assertNotIn('[00:00:03]',text)
                self.assertNotIn('**',text)
                self.assertNotIn('##',text)
                self.assertTrue(document.findall('.//w:pStyle[@w:val="Heading1"]',namespace))
                self.assertTrue(document.findall('.//w:numPr',namespace))
                self.assertTrue(document.findall('.//w:b',namespace))
                self.assertNotIn(b'TargetMode="External"',archive.read('word/_rels/document.xml.rels'))
            if sys.platform!='win32':self.assertEqual(target.stat().st_mode&0o777,0o600)  # Windows: AppData ACLs keep files private

    def test_word_transcript_retains_its_recording_times(self):
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'Transcript.docx'
            export_docx(target,'Transcript','[00:00:03] system: A complete sentence.',summary=False)
            with ZipFile(target) as archive:
                self.assertIn('[00:00:03]',''.join(ET.fromstring(archive.read('word/document.xml')).itertext()))
