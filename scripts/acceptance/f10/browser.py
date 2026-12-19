import sys,time
from playwright.sync_api import sync_playwright,expect
base=sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:9996'
with sync_playwright() as pw:
    import os
    browser=pw.chromium.launch(headless=True, executable_path=os.getenv('F10_CHROMIUM') or None, args=['--no-sandbox'])
    page=browser.new_page(); dialogs=[]; cancel_restore=[False]
    def dialog(d):
        dialogs.append(d.message)
        if cancel_restore[0]: d.dismiss()
        else: d.accept()
    page.on('dialog',dialog)
    page.goto(base+'/admin/'); page.locator('#password').fill('f10-local-only'); page.get_by_role('button',name='Войти').click()
    expect(page.locator('#panel')).to_be_visible(timeout=120000)
    expect(page.locator('#mode option').first).to_be_attached(timeout=120000)
    expect(page.locator('#new')).to_be_enabled(timeout=120000)
    page.locator('#mode').select_option('support')
    expect(page.locator('#new')).to_be_enabled(timeout=15000)
    page.locator('#profileLoad').click(); expect(page.locator('#profileSave')).to_be_enabled(timeout=15000)
    page.locator('#topK').fill('5'); page.locator('#profileSave').click(); expect(page.locator('#message')).to_contain_text('Настройки сохранены')
    page.locator('#new').click(); page.locator('#name').fill('browser.md'); page.locator('#content').fill('Browser acceptance original document'); page.locator('#save').click(); expect(page.locator('#message')).to_contain_text('Сохранено')
    page.locator('#preview').click(); expect(page.locator('#previewResult')).to_contain_text('browser.md'); expect(page.locator('#previewChanges')).not_to_contain_text('a.md'); page.locator('#sync').click(); page.locator('#confirmYes').click(); expect(page.locator('#message')).to_contain_text('Задание')
    expect(page.locator('#snapshotChoice option').first).to_be_attached(timeout=60000)
    expect(page.get_by_role('button',name='browser.md — current')).to_be_visible(timeout=60000)
    first_snapshot=page.locator('#snapshotChoice').input_value()
    page.locator('#sync').click(); page.locator('#confirmYes').click()
    expect(page.locator('#snapshotChoice')).not_to_have_value(first_snapshot,timeout=60000)
    page.locator('#snapshotChoice').select_option(first_snapshot)
    page.wait_for_timeout(5500)
    expect(page.locator('#snapshotChoice')).to_have_value(first_snapshot)
    page.evaluate("window.stableNode=document.querySelector('#documents button')")
    page.wait_for_timeout(5500)
    assert page.evaluate("window.stableNode===document.querySelector('#documents button')")
    page.locator('#content').fill('Browser acceptance changed document'); page.locator('#save').click(); expect(page.locator('#message')).to_contain_text('Сохранено')
    before=page.request.get(base+'/admin/api/jobs').json()
    page.locator('#restore').click()
    expect(page.locator('#confirmDialog')).to_be_visible()
    expect(page.locator('#confirmBody')).to_contain_text(first_snapshot)
    page.locator('#confirmNo').click()
    expect(page.locator('#confirmDialog')).not_to_be_visible()
    assert page.request.get(base+'/admin/api/jobs').json()==before
    expect(page.locator('#content')).to_have_value('Browser acceptance changed document')
    page.locator('#restore').click(); page.keyboard.press('Escape')
    expect(page.locator('#confirmDialog')).not_to_be_visible()
    assert page.request.get(base+'/admin/api/jobs').json()==before
    page.locator('#restore').click(); page.locator('#confirmYes').click(); expect(page.locator('#message')).to_contain_text('Задание восстановления')
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        jobs=page.request.get(base+'/admin/api/jobs').json()
        if jobs and jobs[0]['status']=='succeeded': break
        if jobs and jobs[0]['status']=='failed': raise AssertionError(jobs)
        time.sleep(.2)
    else: raise AssertionError('restore timeout')
    expect(page.locator('#new')).to_be_enabled(timeout=15000)
    page.locator('#refresh').click(); expect(page.locator('#refresh')).to_be_enabled(timeout=15000); page.get_by_role('button',name='browser.md — current').click(); expect(page.locator('#content')).to_have_value('Browser acceptance original document')
    expect(page.locator('#jobs table')).to_be_visible(); expect(page.locator('#snapshots table')).to_be_visible(); page.locator('#content').fill('Unsaved text'); page.wait_for_timeout(6500); expect(page.locator('#content')).to_have_value('Unsaved text'); page.locator('#content').fill('Browser acceptance original document'); page.reload(); expect(page.locator('#panel')).to_be_visible(); expect(page.locator('#logout')).to_be_enabled(); page.locator('#logout').click(); expect(page.locator('#login')).to_be_visible(); assert page.request.get(base+'/admin/api/collections').status == 401; page.wait_for_timeout(5500); expect(page.locator('#login')).to_be_visible()
    browser.close(); print('F10-B BROWSER ACCEPTANCE PASS')
