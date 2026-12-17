"""Real Chromium, actual application routes, isolated local databases and mocked external APIs."""
import os
import socket
import threading
import time
import importlib

import httpx
import pytest
import uvicorn

pytestmark=pytest.mark.skipif(os.getenv("NEXUS_BROWSER_LIVE")!="1",reason="optional Chromium acceptance")


def test_review_browser_workflow(tmp_path,monkeypatch):
    from playwright.sync_api import sync_playwright,expect
    from nexus.planning import Planning,Provider
    from tests.test_planning import response,REPO
    from tests.test_engineering_review import RESULT
    from tests.test_critique import CRITIQUE
    from tests.test_repository_context import collector,fixture,COMMIT

    title="<img src=x onerror=alert(1)>"
    result={**RESULT,"findings":[{**RESULT["findings"][0],"title":title}]}
    calls=[]
    def mock(req):
        calls.append(req)
        import json
        payload=json.loads(req.content)
        return httpx.Response(200,json=response(CRITIQUE if payload['text']['format']['name']=='engineering_critique' else result))
    monkeypatch.setenv("NEXUS_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("NEXUS_AI_CRITIQUE","1")
    monkeypatch.delenv("NEXUS_WORKER_TOKEN",raising=False)
    monkeypatch.setattr(Planning,"from_env",classmethod(lambda cls,path,projects:
        cls(path,projects,Provider("fixture-only-key",transport=httpx.MockTransport(mock)),collector=collector(fixture()))))
    monkeypatch.setattr("nexus.auth.ITERATIONS",1000)
    module=importlib.import_module("nexus.app")
    monkeypatch.setattr(module.github,"snapshot",lambda repo:{"state":"unavailable","error":"Mocked for browser acceptance"})
    for username,role in (("operator","operator"),("reviewer","reviewer"),("viewer","viewer")):
        module.auth.set_user(username,role,"fixture-password-123")
    listener=socket.socket()
    listener.bind(("127.0.0.1",0))
    listener.listen(32)
    url=f"http://127.0.0.1:{listener.getsockname()[1]}"
    server=uvicorn.Server(uvicorn.Config(module.app,log_level="warning",access_log=False,proxy_headers=False))
    thread=threading.Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
    thread.start()
    try:
        until=time.monotonic()+10
        while not server.started and time.monotonic()<until:
            time.sleep(.02)
        assert server.started
        with sync_playwright() as pw:
            browser=pw.chromium.launch()
            errors=[]
            def login(user):
                page=browser.new_page()
                page.on("pageerror",lambda e:errors.append(str(e)))
                page.route("**/*",lambda route:route.continue_() if route.request.url.startswith(url+"/") else route.abort())
                page.goto(url)
                page.locator("#login-form input[name=username]").fill(user)
                page.locator("#login-form input[name=password]").fill("fixture-password-123")
                page.locator("#login-form button").click()
                expect(page.locator("#session-user")).to_contain_text(user)
                return page
            op=login("operator")
            expect(op.locator("#planning-form")).to_be_visible()
            expect(op.locator("#task-submit")).to_be_enabled()
            op.locator("#planning-project").select_option(REPO)
            op.locator("#planning-question").fill("Review test coverage")
            op.locator("#planning-mode").select_option("review")
            op.locator("#planning-commit").fill(COMMIT)
            op.locator("#planning-paths").fill("README.md")
            op.get_by_role("button",name="Review exact outbound payload").click()
            expect(op.locator("#planning-review")).to_be_visible()
            assert not calls
            op.locator("#planning-confirm").check()
            op.locator("#planning-send").click()
            finding=op.locator("#planning-findings article")
            expect(finding.locator("h4")).to_have_text(title)
            assert finding.locator("img").count()==0
            assert op.request.get(url+"/api/reviews").json()["items"]==[]
            assert op.request.get(url+"/api/tasks").json()["total"]==0
            task_title=op.locator("#task-form input[name=title]")
            task_title.fill("Existing manual draft")
            finding.get_by_role("button",name="Prepare editable task draft").click()
            expect(task_title).to_have_value("Existing manual draft")
            task_title.fill("")
            finding.get_by_role("button",name="Prepare editable task draft").click()
            expect(task_title).to_have_value(title)
            assert op.request.get(url+"/api/tasks").json()["total"]==0
            op.locator("#task-submit").click()
            expect(op.locator("#task-detail")).to_contain_text("pending approval")
            tasks=op.request.get(url+"/api/tasks").json()
            assert tasks["total"]==1 and tasks["items"][0]["status"]=="pending_approval"
            submit=finding.get_by_role("button",name="Submit for independent review")
            expect(submit).to_be_disabled()
            finding.get_by_role("checkbox").check()
            submit.click()
            expect(op.locator("#review-list article")).to_contain_text("pending")
            assert op.get_by_role("button",name="Accept hypothesis for further work").count()==0
            op.once("dialog",lambda d:d.accept())
            op.get_by_role("button",name="Pin current finding to memory").click()
            expect(op.locator("#memory-list")).to_contain_text("Unverified AI hypothesis")
            op.locator("#memory-project").select_option(REPO)
            op.locator("#memory-title").fill("Manual test observation")
            op.locator("#memory-body").fill("Observed <b>test result</b>.")
            op.locator("#memory-source").fill("Synthetic CI fixture")
            op.locator("#memory-consent").check()
            op.get_by_role("button",name="Save memory note").click()
            expect(op.locator("#memory-list")).to_contain_text("Manual test observation")
            assert op.locator("#memory-list b").count()==0
            reviewer=login("reviewer")
            expect(reviewer.locator("#planning-form")).to_be_hidden()
            expect(reviewer.locator("#task-form")).to_be_hidden()
            reviewer.locator("#memory-query").fill("manual test observation")
            reviewer.get_by_role("button",name="Search memory").click()
            memory=reviewer.locator("#memory-list article")
            expect(memory).to_have_count(1)
            memory.get_by_role("textbox",name="Verification evidence").fill("Reviewed the synthetic fixture and recorded its outcome.")
            memory.get_by_role("checkbox").check()
            memory.get_by_role("button",name="Record human verification").click()
            expect(memory).to_contain_text("Separate-account human verification recorded")
            review=reviewer.locator("#review-list article")
            expect(review).to_contain_text(title)
            review.get_by_role("button",name="Preview AI critique").click()
            expect(review.get_by_role("button",name="Send approved critique")).to_be_disabled()
            assert len(calls)==1
            review.get_by_text("I confirm this exact outbound payload",exact=False).locator("input").check()
            review.get_by_role("button",name="Send approved critique").click()
            expect(review.get_by_text("CORRELATED, UNVERIFIED CRITIQUE",exact=False)).to_be_visible()
            assert len(calls)==2
            assert reviewer.request.get(url+"/api/reviews").json()["items"][0]["critiques"]==[]
            review.get_by_text("I confirm the returned critique",exact=False).locator("input").check()
            review.get_by_role("button",name="Retain critique").click()
            expect(review.get_by_text("Retained critique · revision 1",exact=False)).to_be_visible()
            assert reviewer.request.get(url+"/api/reviews").json()["items"][0]["state"]=="pending"
            synthesis=review.locator("section.synthesis")
            expect(synthesis).to_contain_text("No explicit disagreement reported")
            expect(synthesis).to_contain_text("Actual test files are unavailable.")
            expect(synthesis).to_contain_text("The note mentions testing.")
            save=synthesis.get_by_role("button",name="Save synthesis note")
            expect(save).to_be_disabled()
            synthesis.get_by_role("textbox",name="Synthesis note").fill("Inspect test files <b>before deciding</b>.")
            synthesis.get_by_role("checkbox").check()
            save.click()
            expect(synthesis).to_contain_text("Inspect test files <b>before deciding</b>.")
            assert synthesis.locator("b").count()==0
            saved=reviewer.request.get(url+"/api/reviews").json()["items"][0]
            assert saved["state"]=="pending" and saved["comparisons"][0]["notes"][0]["actor"]=="user:reviewer"
            assert len(calls)==2
            review.get_by_role("textbox",name="Review reasoning").fill("Need more test evidence.")
            review.get_by_role("button",name="Reject finding").click()
            expect(review).to_contain_text("rejected")
            op.once("dialog",lambda d:d.accept())
            op.get_by_role("button",name="Delete review and history").click()
            expect(op.locator("#review-list article")).to_have_count(0)
            expect(op.locator("#memory-list article")).to_have_count(1)
            expect(op.locator("#memory-list")).to_contain_text("Manual test observation")
            viewer=login("viewer")
            expect(viewer.locator("#memory-panel")).to_be_hidden()
            assert viewer.request.get(url+"/api/memory").status==403
            expect(viewer.locator("#review-panel")).to_be_hidden()
            expect(viewer.locator("#planning-form")).to_be_hidden()
            expect(viewer.locator("#task-form")).to_be_hidden()
            assert viewer.request.get(url+"/api/reviews").status==403
            assert len(calls)==2
            assert not errors,errors
            browser.close()
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        listener.close()
    assert not thread.is_alive()
