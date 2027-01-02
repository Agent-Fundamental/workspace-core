from pathlib import Path
import shutil
import subprocess

import pytest


def test_chat_writing_review_in_chrome(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome:
        pytest.skip("Requires Chrome or Chromium")
    web = Path(__file__).resolve().parents[1] / "web"
    html = (web / "index.html").read_text().replace('="/', '="' + web.as_uri() + '/')
    html = html.replace("<head>", """<head><script>
      document.documentElement.setAttribute('data-web','');
      window.writes = [];
      window.fetch = async (url, options) => {
        const payload = JSON.parse(options?.body || '{}');
        if (payload.action && payload.action !== 'list') window.writes.push(payload);
        return {ok:true,json:async()=>({drafts:[],knowledge:[],items:[],projects:['scratch'],
          targets:{},jobs:[],budget:{used:0,limit:120}})};
      };
    </script>""")
    html = html.replace("</body>", """<script>
      addEventListener('load', async () => {
        await new Promise(resolve => setTimeout(resolve,100));
        const check = (value, message) => {
          if (!value) { document.title = message; throw Error(message); }
        };
        const job = {status:'done',id:'a'.repeat(32),prompt:'PRIVATE PROMPT',
          history:'PRIVATE HISTORY',project:'scratch',output:'# Public title\\n\\nPublic body'};
        check(!window.startChatDraft({...job,status:'running'}),'reject unfinished');
        check(!window.startChatDraft({...job,output:''}),'reject empty');
        check(window.deskUI.chatContent({...job,target:'hub',output:'https://cc.khoindq.com/#/s/example\\n' + job.output}).body === 'Public body','strip session link');
        check(window.deskUI.chatContent({...job,target:'pc',project:'reading',output:job.output+'\\n\\n> Snapshot 0123456789ab'}).body === 'Public body','strip snapshot');
        check(window.startChatDraft(job),'open draft');
        check(document.getElementById('article-title').value === 'Public title','heading title');
        check(document.getElementById('article-body').value === 'Public body','output only');
        check(!document.getElementById('article-body').hidden,'editable body');
        document.getElementById('article-body').value = 'Unsaved edit';
        window.confirm = () => false;
        check(!window.startChatDraft(job),'honor unsaved cancel');
        check(document.getElementById('article-body').value === 'Unsaved edit','preserve edits');
        check(await window.inventoryUI.proposeJob(job),'open proposal');
        const dialog = document.querySelector('.inventory-dialog');
        check(dialog.open && dialog.querySelector('textarea').value === 'Public body','review proposal');
        dialog.querySelector('textarea').value = 'Edited proposal';
        check(!await window.inventoryUI.proposeJob({...job,output:'Replacement'}),'keep open proposal');
        check(dialog.querySelector('textarea').value === 'Edited proposal','preserve proposal edits');
        check(!window.writes.length,'review before writes');
        check(document.getElementById('article-body').value === 'Unsaved edit','proposal preserves draft');
        document.title = 'writing passed';
      });
    </script></body>""")
    page = tmp_path / "writing.html"
    page.write_text(html)
    result = subprocess.run([chrome, "--headless", "--disable-background-networking",
                             f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=2000",
                             "--dump-dom", page.as_uri()], capture_output=True, timeout=30, check=True)
    title = result.stdout.partition(b"<title>")[2].partition(b"</title>")[0]
    assert title == b"writing passed"
