"""Real Chromium browser acceptance on a disposable F12 instance."""
import argparse
import json
from pathlib import Path
import sys
import time

from playwright.sync_api import sync_playwright, expect

def main():
    assert sys.version_info[:3]==(3,14,4), sys.version
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(accept_downloads=True)
        page.set_default_timeout(20000)
        errors=[]
        page.on("pageerror",lambda e: errors.append(str(e)))
        try:
            page.goto(args.url+"/admin/")
            page.locator("#password").fill("f12-c-isolated-admin")
            page.locator("#login button").click()
            expect(page.locator("#panel")).to_be_visible()
            expect(page.locator("#mode")).to_have_value("default",timeout=60000)
            expect(page.locator("#mode option")).to_have_count(1)
            expect(page.locator("#runtimeStatus")).to_contain_text("KB: ready",timeout=60000)
            assert page.request.get(args.url+"/health").ok
            assert page.request.get(args.url+"/health/ready").status==503
            page.get_by_text("Работа с документами",exact=True).click()
            page.locator("#batchFiles").set_input_files([
                {"name":"alpha.md","mimeType":"text/markdown","buffer":b"# Alpha\n"+b"Isolated browser acceptance document. "*12},
                {"name":"beta.txt","mimeType":"text/plain","buffer":b"Second isolated test document. "*12},
            ])
            page.locator("#batchPreview").click()
            expect(page.locator("#batchRows")).to_contain_text("alpha.md")
            expect(page.locator("#batchRows")).to_contain_text("beta.txt")
            page.locator("#batchCommit").click()
            expect(page.locator("#confirmDialog")).to_be_visible()
            page.locator("#confirmNo").click()
            expect(page.locator("#batchRows")).to_contain_text("alpha.md")
            assert not page.request.get(args.url+"/admin/api/jobs").json()
            page.locator("#batchCommit").click()
            page.locator("#confirmYes").click()
            def wait_job():
                end=time.monotonic()+90
                while time.monotonic()<end:
                    response=page.request.get(args.url+"/admin/api/jobs")
                    assert response.ok
                    jobs=response.json()
                    if jobs and all(j["status"] not in ("queued","running") for j in jobs):
                        assert all(j["status"]=="succeeded" for j in jobs), jobs
                        return len(jobs)
                    time.sleep(.25)
                raise AssertionError("Job completion timeout")
            count=wait_job()
            page.locator("#refresh").click()
            expect(page.locator("#documents")).to_contain_text("alpha.md")
            expect(page.locator("#documents")).to_contain_text("beta.txt")
            page.screenshot(path=str(args.output/"documents.png"),full_page=True)
            page.locator("#content").fill("Unsaved browser acceptance draft")
            # Automatic UI refresh must not overwrite an editor draft.
            page.wait_for_timeout(6500)
            expect(page.locator("#content")).to_have_value("Unsaved browser acceptance draft")
            page.locator("#new").click()
            expect(page.locator("#confirmDialog")).to_be_visible()
            page.locator("#confirmYes").click()
            expect(page.locator("#content")).to_have_value("")
            page.get_by_text("Коллекции и перенос конфигурации",exact=True).click()
            page.locator("#catalogList").click()
            expect(page.locator("#catalogRows")).to_contain_text("default")
            page.locator("#catalogMode").fill("browser_demo")
            page.locator("#catalogCollection").fill("browser_demo")
            page.locator("#catalogPreview").click()
            expect(page.locator("#catalogChanges")).to_contain_text("browser_demo")
            page.locator("#catalogDownload").click()
            expect(page.locator("#confirmDialog")).to_be_visible()
            with page.expect_download() as download:
                page.locator("#confirmYes").click()
            download.value.save_as(str(args.output/"catalog-plan.json"))
            page.locator("#configExport").click()
            expect(page.locator("#confirmDialog")).to_be_visible()
            with page.expect_download() as download:
                page.locator("#confirmYes").click()
            download.value.save_as(str(args.output/"configuration.json"))
            data=json.loads((args.output/"configuration.json").read_text(encoding="utf-8"))
            assert "data_dir" not in json.dumps(data) and "sha256" not in json.dumps(data)
            expect(page.locator("#mode option")).to_have_count(1)
            page.screenshot(path=str(args.output/"catalog.png"),full_page=True)
            page.reload()
            expect(page.locator("#mode")).to_have_value("default")
            page.get_by_text("Работа с документами",exact=True).click()
            page.locator("#clearCollection").click()
            expect(page.locator("#batchRows")).to_contain_text("alpha.md")
            page.locator("#batchCommit").click()
            expect(page.locator("#confirmDialog")).to_be_visible()
            page.locator("#confirmNo").click()
            assert len(page.request.get(args.url+"/admin/api/jobs").json())==count
            page.locator("#batchCommit").click()
            page.locator("#confirmYes").click()
            end=time.monotonic()+90
            while time.monotonic()<end:
                jobs=page.request.get(args.url+"/admin/api/jobs").json()
                if len(jobs)>count and all(j["status"] not in ("queued","running") for j in jobs):
                    assert all(j["status"]=="succeeded" for j in jobs),jobs
                    break
                time.sleep(.25)
            else:
                raise AssertionError("Clear timeout")
            page.locator("#refresh").click()
            expect(page.locator("#documents")).not_to_contain_text("alpha.md")
            expect(page.locator("#documents")).not_to_contain_text("beta.txt")
            expect(page.locator("#mode")).to_have_value("default")
            page.locator("#logout").click()
            expect(page.locator("#login")).to_be_visible()
            assert page.request.get(args.url+"/admin/api/collections").status==401
            assert not errors,errors
            print("F12-C C01 CHROMIUM BROWSER PASS")
        finally:
            page.screenshot(path=str(args.output/"last-page.png"),full_page=True)
            browser.close()

if __name__=="__main__":
    main()
