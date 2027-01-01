from pathlib import Path
import shutil
import subprocess

import pytest


def test_conversation_ui_in_chrome(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome:
        pytest.skip("Requires Chrome or Chromium")
    web = Path(__file__).resolve().parents[1] / "web"
    html = (web / "index.html").read_text().replace('="/', '="' + web.as_uri() + '/')
    html = html.replace("<head>", """<head><script>
      document.documentElement.setAttribute('data-web','');
      localStorage.removeItem('workspace.job-route');
      const job = (id, status, mode, prompt) => ({id, thread:id, status, mode, prompt,
        target:'pc', agent:'codex', project:'scratch', created:1, due:0, minutes:5,
        output:'Fixture feedback', tokens:100, usd:0.01});
      window.fixture = {jobs:[job('a'.repeat(32),'done','plan','Brainstorm a reading app'),
        job('b'.repeat(32),'running','task','Build the outline'),
        job('c'.repeat(32),'done','task','Review a draft'),
        {...job('d'.repeat(32),'done','task','Empty result'),output:''}],
        targets:{pc:{enabled:true,online:true,projects:['scratch'],agents:['codex']},
          hub:{enabled:false,online:false,projects:['scratch'],agents:['claude']}},
        budget:{used:15,limit:120},items:[],projects:['scratch']};
      window.fixture.jobs[0].suggestions = ['Draft the home screen', 'Add a reading list', 'x'.repeat(4001), '📕'.repeat(3000)];
      window.sent = [];
      window.fetch = async (_, options) => {
        const body = JSON.parse(options?.body || '{}');
        if (body.action === 'create') {
          window.sent.push(body);
          if (window.rejectNext) {
            window.rejectNext = false;
            return {ok:false,status:400,json:async()=>({error:'Rejected'})};
          }
          const fail = window.failNext;
          window.failNext = false;
          window.fixture.jobs.unshift({...job(body.id,'queued',body.mode,body.prompt),
            ...body, thread:body.thread || body.id, created:2, output:''});
          if (fail) {
            window.fixture.jobs[0].status = 'done';
            throw Error('Fixture response lost');
          }
        }
        return {ok:true,json:async()=>window.fixture};
      };
    </script>""")
    html = html.replace("</body>", """<script>
      addEventListener('load', async () => {
        const wait = () => new Promise(resolve => setTimeout(resolve,100));
        const check = (value, message) => {
          if (!value) {
            document.title = message;
            throw Error(message);
          }
        };
        await wait();
        const form = document.querySelector('.rq-composer');
        const prompt = form.querySelector('textarea');
        const submit = form.querySelector('[type=submit]');
        const route = form.querySelectorAll('select');
        check(form.querySelector('.rq-modes button').getAttribute('aria-pressed') === 'true','default ask');
        window.confirm = () => true;
        prompt.value = 'Abandoned first draft';
        document.querySelector('.rq-new').click();
        check(!prompt.value,'new chat clears discarded draft');
        document.querySelector('[data-filter=reviewing]').click();
        check(document.querySelectorAll('.rq-conversation').length === 1,'review filter');
        document.querySelector('.rq-conversation').click();
        check(document.querySelector('.rq-answer').textContent === 'Fixture feedback','visible output');
        check([...route].every(select => select.disabled),'fixed route');
        prompt.value = 'Please explain the tradeoff';
        form.requestSubmit();
        await wait();
        check(window.sent[0].mode === 'ask' && window.sent[0].thread === 'c'.repeat(32)
          && window.sent[0].after === 'c'.repeat(32),'followup payload');
        check(submit.disabled && prompt.disabled,'active thread locked');
        check(!localStorage.getItem('workspace.job-route'),'reply preserves new chat default');
        document.querySelector('.rq-new').click();
        check(!prompt.disabled && !route[0].disabled,'new chat unlocks');
        document.querySelector('[data-filter=tasks]').click();
        document.querySelector('.rq-conversation').click();
        check(document.querySelectorAll('.rq-suggestion').length === 3,'only valid drafts');
        form.querySelectorAll('.rq-modes button')[2].click();
        check(!prompt.required && prompt.validity.valid,'plan from current discussion');
        const first = document.querySelector('.rq-suggestion');
        first.focus();
        window.remote.close(); window.remote.open();
        await wait();
        check(first === document.activeElement,'retain suggestion focus');
        document.querySelector('.rq-suggestion').click();
        check(prompt.value === 'Draft the home screen' && window.sent.length === 1,'draft only');
        check(form.querySelectorAll('.rq-modes button')[1].getAttribute('aria-pressed') === 'true','task conversion');
        form.requestSubmit();
        await wait();
        check(window.sent[1].mode === 'task' && window.sent[1].after === 'a'.repeat(32),'converted task');
        document.querySelector('.rq-new').click();
        prompt.value = '/break';
        form.requestSubmit();
        check(window.sent.length === 2 && !prompt.validity.valid,'shortcut needs prior dialogue');
        prompt.value = 'Plan a small reading app';
        prompt.dispatchEvent(new Event('input',{bubbles:true}));
        form.querySelectorAll('.rq-modes button')[2].click();
        form.requestSubmit();
        await wait();
        check(window.sent[2].mode === 'plan' && !window.sent[2].thread && !window.sent[2].after,'new plan command');
        window.fixture.jobs[0].status = 'done';
        window.remote.close(); window.remote.open();
        await wait();
        prompt.value = 'Explain the next step';
        window.failNext = true;
        form.requestSubmit();
        await wait();
        window.remote.close(); window.remote.open();
        await wait();
        const uncertain = window.sent[3];
        check(prompt.value === 'Explain the next step','retain uncertain draft');
        prompt.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', shiftKey:true, bubbles:true}));
        prompt.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', isComposing:true, bubbles:true}));
        check(window.sent.length === 4,'newline and IME do not send');
        prompt.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true, cancelable:true}));
        await wait();
        check(window.sent[4].id === uncertain.id && window.sent[4].after === uncertain.after,'idempotent retry after lost response');
        window.fixture.jobs[0].status = 'done';
        window.remote.close(); window.remote.open();
        await wait();
        prompt.value = 'Try again after another tab replied';
        window.rejectNext = true;
        form.requestSubmit();
        await wait();
        window.fixture.jobs.unshift({...window.fixture.jobs[0],id:'e'.repeat(32),created:3});
        window.remote.close(); window.remote.open();
        await wait();
        window.confirm = () => false;
        form.requestSubmit();
        check(window.sent.length === 6,'do not silently reply to a new message');
        window.confirm = () => true;
        form.requestSubmit();
        await wait();
        check(window.sent[6].id !== window.sent[5].id && window.sent[6].after === 'e'.repeat(32),'refresh after rejection');
        window.fixture.jobs[0].status = 'done';
        window.remote.close(); window.remote.open();
        await wait();
        form.querySelectorAll('.rq-modes button')[2].click();
        prompt.value = 'Idea';
        prompt.dispatchEvent(new Event('input',{bubbles:true}));
        prompt.value = '';
        prompt.dispatchEvent(new Event('input',{bubbles:true}));
        window.fixture.jobs.unshift({...window.fixture.jobs[0],id:'f'.repeat(32),created:4});
        window.remote.close(); window.remote.open();
        await wait();
        window.confirm = () => false;
        form.requestSubmit();
        check(window.sent.length === 7,'empty plan still checks for a newer turn');
        document.title = 'conversation passed';
      });
    </script></body>""")
    page = tmp_path / "conversation.html"
    page.write_text(html)
    result = subprocess.run([chrome, "--headless", "--disable-background-networking",
                             f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=3000",
                             "--dump-dom", page.as_uri()], capture_output=True, timeout=30, check=True)
    title = result.stdout.partition(b"<title>")[2].partition(b"</title>")[0]
    assert title == b"conversation passed"
