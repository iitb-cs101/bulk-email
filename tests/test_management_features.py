import tempfile
import unittest
from pathlib import Path
from campaign_store import CampaignStore
from data_merge import merge_additional_rows

class ManagementFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        self.store=CampaignStore(root/'campaign_data',root/'db.sqlite3')
    def tearDown(self): self.tmp.cleanup()

    def test_template_create_update_delete(self):
        tid=self.store.save_template('Quiz notice','Subject','<p>Hello</p>','Course')
        self.assertEqual(self.store.list_templates()[0]['id'],tid)
        self.store.save_template('Updated','New','<p>Body</p>','Exam',tid)
        self.assertEqual(self.store.list_templates()[0]['name'],'Updated')
        self.store.delete_template(tid)
        self.assertEqual(self.store.list_templates(),[])

    def test_contact_import_upsert_and_group(self):
        first=self.store.import_contacts('CS101','Batch A',[{'Email':'a@example.com','Name':'A','Roll':'1'}, {'Email':'b@example.com','Name':'B'}])
        self.assertEqual(first['imported'],2)
        second=self.store.import_contacts('CS101','Updated',[{'Email':'a@example.com','Name':'A2','Roll':'1'}])
        self.assertEqual(second['updated'],1)
        group,contacts=self.store.group_contacts(first['group_id'])
        self.assertEqual(group['name'],'CS101')
        self.assertEqual(len(contacts),2)
        self.assertEqual(next(c for c in contacts if c['email']=='a@example.com')['data']['Name'],'A2')

    def test_contact_import_maps_custom_email_column(self):
        result=self.store.import_contacts('Recruitment','Candidates',[
            {'ApplicationNumber':'R001','Name':'Candidate A','ContactEmail':'a@example.com'}
        ], email_column='ContactEmail')
        group,contacts=self.store.group_contacts(result['group_id'])
        self.assertEqual(contacts[0]['email'],'a@example.com')
        self.assertEqual(contacts[0]['data']['Email'],'a@example.com')
        self.assertEqual(contacts[0]['data']['ApplicationNumber'],'R001')

    def test_campaign_duplicate_creates_independent_copy(self):
        job={"headers":["Email"],"rows":[{"Email":"a@example.com"}],"filename":"list.csv",
             "common_attachments":[],"personalised_files":[],"personalised_mapping":{},
             "attachment_identifier":None,"attachment_report":{}}
        original=self.store.save("Original",job,"Subject","<p>Body</p>")
        duplicate=self.store.duplicate(original,"Copy")
        self.assertNotEqual(original,duplicate)
        self.assertEqual(self.store.load(duplicate)["campaign"]["name"],"Copy")

    def test_analytics_empty_and_contact_counts(self):
        self.store.import_contacts('Candidates','',[{'Email':'x@example.com'}])
        data=self.store.analytics()
        self.assertEqual(data['contacts'],1)
        self.assertEqual(data['contact_groups'],1)
        self.assertEqual(data['totals']['runs'],0)

    def test_additional_campaign_data_merges_by_roll_without_overwriting_contacts(self):
        base=[{"Email":"a@example.com","Roll":"01","Name":"A"},{"Email":"b@example.com","Roll":"02","Name":"B"}]
        extra=[{"Roll":"02","LabVenue":"SL2","MachineNumber":"83"},{"Roll":"01","LabVenue":"SL1","MachineNumber":"14"}]
        merged,headers,report=merge_additional_rows(base,["Email","Roll","Name"],["Roll","LabVenue","MachineNumber"],extra,"Roll","Roll")
        self.assertEqual(headers,["Email","Roll","Name","LabVenue","MachineNumber"])
        self.assertEqual(merged[0]["LabVenue"],"SL1")
        self.assertEqual(merged[1]["MachineNumber"],"83")
        self.assertEqual(merged[0]["Email"],"a@example.com")
        self.assertEqual(report["matched"],2)
        self.assertEqual(report["missing_count"],0)

    def test_additional_data_reports_missing_and_extra_records(self):
        base=[{"Email":"a@example.com","Roll":"01"},{"Email":"b@example.com","Roll":"02"}]
        extra=[{"Roll":"01","Marks":"9"},{"Roll":"99","Marks":"10"}]
        merged,headers,report=merge_additional_rows(base,["Email","Roll"],["Roll","Marks"],extra,"Roll","Roll")
        self.assertIsNone(merged[1].get("Marks"))
        self.assertEqual(report["missing_count"],1)
        self.assertEqual(report["extra_record_count"],1)

    def test_additional_data_rejects_duplicate_keys_and_column_collisions(self):
        base=[{"Email":"a@example.com","Roll":"01"}]
        with self.assertRaisesRegex(ValueError,"duplicate"):
            merge_additional_rows(base,["Email","Roll"],["Roll","Marks"],[{"Roll":"01","Marks":"1"},{"Roll":"01","Marks":"2"}],"Roll","Roll")
        with self.assertRaisesRegex(ValueError,"already exist"):
            merge_additional_rows(base,["Email","Roll"],["Roll","Email"],[{"Roll":"01","Email":"other@example.com"}],"Roll","Roll")

if __name__=='__main__': unittest.main()
