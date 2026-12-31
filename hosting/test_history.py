import hashlib
import json
import unittest
from unittest.mock import Mock, patch
from botocore.exceptions import ClientError
import history
import complete


class History(unittest.TestCase):
    def test_prior_chain(self):
        rows = json.loads(history.Path(history.__file__).with_name("prior.json").read_text("utf8"))["entries"]
        for newer, older in zip(rows, rows[1:]):
            self.assertGreater(newer["published"], older["published"])
            self.assertEqual(newer["previous"], older["commit"])

    def test_titles(self):
        self.assertEqual(history.change_titles([{"commit": {"message": s}} for s in (
            "fix detail", "Merge pull request #12 from project/update\n\nImprove search\n\nDetails",
            "Merge pull request #13 from project/edit\n\nUpdate names")]),
            ["Update names (#13)", "Improve search (#12)"])

    @patch.dict("os.environ", GITHUB_REPOSITORY="example/repo")
    @patch("history.subprocess.check_output", return_value='{"commits":[{"commit":{"message":"Change"}}]}')
    @patch("history.get_json")
    def test_stale(self, get, compare):
        get.side_effect = [{"commit": "a"*40, "historyEnabled": True}, {"entries":[{"commit":"c"*40}]}]
        with self.assertRaisesRegex(ValueError, "history mismatch"):
            history.prepare("example.org","a"*40,"b"*40)

    @patch.dict("os.environ", GITHUB_REPOSITORY="example/repo")
    @patch("history.subprocess.check_output", return_value='{"commits":[{"commit":{"message":"Change"}}]}')
    @patch("history.get_json")
    def test_missing_prior(self, get, compare):
        receipt = {"entries":[{"commit":"c"*40, "repository":"example/repo"}]}
        get.side_effect = [{"commit":"a"*40, "historyEnabled":True},
                           history.HTTPError("https://example.org/",404,"Missing",{},None),receipt]
        client = Mock()
        client.get_paginator.return_value.paginate.return_value = [{"Contents":[
            {"Key":"assets/publications/" + "c"*40 + ".json","LastModified":1}]}]
        next_entry, prior = history.prepare("example.org","a"*40,"b"*40,client,"bucket")
        self.assertEqual(next_entry["previous"],"a"*40)
        self.assertEqual(prior,receipt)

    def test_immutable_pages(self):
        client = Mock()
        def put(**args):
            self.assertEqual(args["IfNoneMatch"], "*")
            self.assertEqual(args["ServerSideEncryption"], "AES256")
            return {"ETag": hashlib.md5(args["Body"], usedforsecurity=False).hexdigest()}
        client.put_object.side_effect = put
        entry = dict(commit="b"*40, previous="a"*40)
        history.record(client, "bucket", entry, {"entries":[{"commit":f"{n:040x}"} for n in range(25)]})
        data = json.loads(client.put_object.call_args.kwargs["Body"])
        self.assertEqual(len(data["entries"]), 25)
        self.assertEqual(data["older"], f"{24:040x}")
        self.assertEqual(data["entries"][0]["commit"], entry["commit"])
        seed = json.loads(history.Path(history.__file__).with_name("prior.json").read_text("utf8"))
        history.record(client,"bucket",entry,{"entries":[entry]*24 + seed["entries"]})
        data = json.loads(client.put_object.call_args.kwargs["Body"])
        self.assertIsNone(data["older"])
        self.assertEqual(data["entries"][25:],seed["entries"])
        client.put_object.side_effect = ClientError({"Error":{"Code":"PreconditionFailed"}},"put_object")
        history.record(client,"bucket",entry,{"entries":[]})
        client.put_object.side_effect = ClientError({"Error":{"Code":"AccessDenied"}},"put_object")
        with self.assertRaises(ClientError):
            history.record(client,"bucket",entry,{"entries":[]})

    def test_stack_boundaries(self):
        base = {"Description":"Demo","Resources":{"WebAcl":{},
                "ViewerRequest":{"Properties":{"Name":"Website-Selector"}}},"Parameters":{"TermRoutes":{}}}
        site = {"Description":"Demo","StackName":"Website"}
        with patch("complete.automation.template",return_value={}), patch("complete.feedback.template",return_value={}):
            self.assertEqual(set(complete.templates(base,site,"123","subject")),{"publishing","feedback"})
            with self.assertRaisesRegex(ValueError,"Feedback stack mismatch"):
                complete.templates(base,site,"123","subject",intake={"StackId":"another stack"})
            with self.assertRaisesRegex(ValueError,"Deploy feedback"):
                complete.templates(base,site,"123","subject",topic="some alarm")

class Retry(unittest.TestCase):
    @patch.dict("os.environ", GITHUB_SHA="b"*40, GITHUB_REF="refs/heads/main", SITE_STACK="Demo",
                DOMAIN="example.org", ACCOUNT="demo", GITHUB_STEP_SUMMARY=history.os.devnull)
    @patch("publish.head", return_value="b"*40)
    @patch("publish.subprocess.run")
    @patch("publish.history.prepare", return_value=({"commit":"b"*40}, {"entries":[]}))
    @patch("publish.history.record")
    @patch("publish.urllib.request.urlopen")
    @patch("publish.boto3.client")
    def run_case(self, interrupt, client, url, record, prepare, upload, head):
        import io, publish
        live = "a"*40
        def stack(**kwargs):
            outputs = [{"OutputKey":k,"OutputValue":v} for k,v in {"ReleaseId":live,"Bucket":"test"}.items()]
            return {"Stacks":[{"StackStatus":"UPDATE_COMPLETE","Outputs":outputs}]}
        def invoke(**kwargs):
            nonlocal live
            request = json.loads(kwargs["Payload"])
            self.assertEqual(live, request["expected"])
            old, live = live, request["commit"]
            return {"Payload":io.StringIO(json.dumps(dict(commit=live, previous=old, verified=True)))}
        client.return_value.describe_stacks.side_effect = stack
        client.return_value.invoke.side_effect = invoke
        url.side_effect = lambda *a, **k: io.StringIO(json.dumps(dict(commit=live)))
        if interrupt:
            record.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                publish.publish()
            self.assertEqual(live, "b"*40)
            record.reset_mock(side_effect=True)
        else:
            publish.publish()
        publish.publish()
        self.assertEqual(url.call_count, 2)
        self.assertEqual(record.call_count, 1)

    def test_completed_then_retried(self):
        self.run_case(False)

    def test_interrupted_then_retried(self):
        self.run_case(True)
