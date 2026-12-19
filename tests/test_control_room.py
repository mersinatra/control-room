"""Run with python -m unittest discover -s tests -v after installing Playwright
(python -m pip install 'playwright>=1.45' && python -m playwright install chromium).
"""
import json
import shutil
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class ControlRoom(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Serve only the app files under a GitHub Pages-style subpath.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        public = Path(tmp.name) / 'control-room'
        public.mkdir()
        root = Path(__file__).resolve().parents[1]
        for pattern in ('index.html', 'sw.js', '*.webmanifest', '*.png'):
            for file in root.glob(pattern):
                shutil.copy(file, public)
        handler = partial(Handler, directory=tmp.name)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.url = f'http://127.0.0.1:{server.server_port}/control-room/'
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which('chromium'))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = p = self.browser.new_page(
            viewport={'width': 390, 'height': 844}, is_mobile=True,
            has_touch=True, timezone_id='Pacific/Auckland', locale='en-NZ')
        self.addCleanup(p.close)
        self.errors = []
        p.on('pageerror', lambda error: self.errors.append(str(error)))
        p.set_default_timeout(5000)
        p.clock.set_fixed_time('2026-07-01T00:00:00Z')
        p.goto(self.url)
        p.wait_for_function('!!navigator.serviceWorker.controller')

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def state(self):
        return self.page.evaluate("JSON.parse(localStorage.getItem('controlroom.v1'))")

    def test_failed_restore_preserves_state_and_allows_retry(self):
        p = self.page
        p.click('#taskList .star')
        p.click('#taskList .check')
        original = self.state()
        p.click('[data-tab=more]')
        backup = json.dumps(dict(app='control-room', version=2, currency='AUD',
                                 items=[dict(kind='task', title='Restored')]))
        p.fill('#impText', backup)
        p.click('#impBtn')
        self.assertEqual(self.state(), original)
        p.evaluate("""() => {
          window.write = Storage.prototype.setItem;
          Storage.prototype.setItem = () => {throw new DOMException('Full','QuotaExceededError')};
        }""")
        p.click('#impBtn')
        self.assertIn('failed', p.inner_text('#impNote').lower())
        self.assertNotIn('restored', p.inner_text('#toast').lower())
        self.assertEqual(p.input_value('#impText'), backup)
        self.assertEqual(self.state(), original)
        self.assertEqual(p.evaluate('__cr.items()'), original['items'])
        self.assertEqual(p.evaluate('__cr.hist()'), original['hist'])
        self.assertEqual(p.input_value('#currency'), 'NZD')
        p.evaluate('() => {Storage.prototype.setItem = window.write}')
        p.click('#impBtn')
        p.click('#impBtn')
        self.assertEqual(p.input_value('#impText'), '')
        p.reload()
        self.assertEqual(self.state()['settings']['currency'], 'AUD')
        self.assertEqual(p.evaluate('__cr.items().map(x=>x.title)'), ['Restored'])
        self.assertEqual(self.state()['focus']['ids'], [])
        self.assertEqual(self.state()['hist'], [])

    def test_bill_overrides_preview_and_reset(self):
        p = self.page
        p.click('#clearEx')
        p.fill('#tTitle', 'Netflix $19.99 monthly')
        p.click('#optBtn')
        p.click('[data-q="1"]')
        self.assertIn('Tomorrow', p.inner_text('#qaText'))
        p.click('#addForm [type=submit]')
        first = self.state()['items'][0]
        self.assertEqual((first['due'], first['every'], first['amount']),
                         ('2026-07-02', 'month', 19.99))
        p.fill('#tTitle', 'Insurance $100 tomorrow')
        p.click('#optBtn')
        p.fill('#tDue', '2026-08-25')
        p.select_option('#tEvery', 'year')
        p.fill('#tTitle', 'Insurance $125 tomorrow')
        self.assertIn('25 Aug', p.inner_text('#qaText'))
        p.press('#tTitle', 'Enter')
        p.fill('#tTitle', 'Gym $40')
        p.press('#tTitle', 'Enter')
        p.reload()
        _, second, third = self.state()['items']
        self.assertEqual((second['due'], second['every'], second['amount']),
                         ('2026-08-25', 'year', 125))
        self.assertEqual((third['due'], third['every']), ('2026-07-31', ''))

    def test_one_completion_per_day_across_views_and_undo(self):
        p = self.page
        p.click('#clearEx')
        p.fill('#tTitle', 'Water plants every Monday')
        p.click('#optBtn')
        p.fill('#tDue', '2026-06-29')
        p.press('#tTitle', 'Enter')
        # Hold a stale button to exercise the guard as well as the visible UI.
        p.evaluate("""() => {
          const button = document.querySelector('#taskList .check');
          button.click();
          button.click();
        }""")
        p.reload()
        self.assertEqual(self.state()['items'][0]['due'], '2026-07-06')
        self.assertEqual(p.inner_text('#heroBig'), '1 of 1 done')
        self.assertEqual(p.evaluate('__cr.reviewData().done'), 1)
        self.assertEqual(p.locator('#taskList .scheduled').count(), 1)
        p.click('[data-tab=week]')
        self.assertIn('Water plants', p.inner_text('#days'))
        self.assertEqual(p.locator('#days .check').count(), 0)
        p.click('[data-tab=today]')
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['items'][0]['due'], '2026-06-29')
        self.assertEqual(p.evaluate('__cr.reviewData().done'), 0)
        p.click('#taskList .check')
        p.clock.set_fixed_time('2026-07-06T00:00:00Z')
        p.reload()
        p.click('#taskList .check')
        self.assertEqual(p.evaluate('__cr.reviewData().done'), 2)
        self.assertEqual(self.state()['items'][0]['due'], '2026-07-13')

    def test_offline_launch_and_manifest(self):
        p = self.page
        p.click('#clearEx')
        p.context.set_offline(True)
        response = p.reload()
        self.assertTrue(response.from_service_worker)
        self.assertEqual(p.inner_text('#heroBig'), 'Nothing due')
        manifest = p.evaluate("async () => (await fetch(document.querySelector('link[rel=manifest]').href)).json()")
        self.assertEqual(manifest['start_url'], './')
        self.assertEqual(manifest['scope'], './')
        self.assertEqual(manifest['display'], 'standalone')
        self.assertEqual({i['sizes'] for i in manifest['icons']}, {'192x192', '512x512'})
        for icon in manifest['icons']:
            size = p.evaluate("""async src => {
              const img = new Image(); img.src=src; await img.decode();
              return img.naturalWidth+'x'+img.naturalHeight;
            }""", icon['src'])
            self.assertEqual(size, icon['sizes'])

    def test_responsive_views(self):
        p = self.page
        self.assertLess(p.locator('#taskList .row').first.bounding_box()['y'], 520)
        for width in (320, 390, 900, 1280):
            p.set_viewport_size({'width': width, 'height': 844})
            for tab in ('today', 'week', 'habits', 'bills', 'more'):
                p.click(f'[data-tab={tab}]')
                self.assertTrue(p.locator('#v-'+tab).is_visible())
                self.assertLessEqual(p.evaluate('document.documentElement.scrollWidth'), width)
                if tab == 'today':
                    self.assertEqual(p.locator('.legend .chip:visible').count(), 6)
                    self.assertTrue(p.locator('.legend').evaluate('el => el.scrollWidth <= el.clientWidth'))

    def test_file_import_legacy_history_and_focus(self):
        p = self.page
        p.click('[data-tab=more]')
        log = dict(id='t', d='2026-07-01', a='home')
        item = dict(id='t', kind='task', title='Walk', repeat='daily',
                    lastDone='2026-07-01', due='2026-07-02', prevDue='2026-07-01')
        data = json.dumps(dict(app='control-room', items=[item], hist=[log, log]))
        p.set_input_files('#impFile', {'name': 'backup.json', 'mimeType': 'application/json',
                                       'buffer': (data+'\n').encode()})
        p.wait_for_function("document.querySelector('#impNote').textContent.includes('confirm')")
        p.click('#impBtn')
        p.click('[data-tab=today]')
        self.assertEqual(self.state()['hist'], [log])
        self.assertEqual(p.inner_text('#heroBig'), '1 of 1 done')
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['hist'], [])
        p.click('#taskList .star')
        p.click('#focusCard .check')
        self.assertEqual(p.inner_text('#heroBig'), '1 of 1 done')
        self.assertEqual(p.locator('#days .scheduled').count(), 1)
        p.click('#focusCard .check')
        self.assertEqual(self.state()['hist'], [])
        self.assertEqual(self.state()['items'][0]['due'], '2026-07-01')

    def test_quick_add_types_and_undo_delete(self):
        p = self.page
        p.click('#clearEx')
        p.fill('#tTitle', 'Gym 3x a week')
        p.press('#tTitle', 'Enter')
        p.fill('#tTitle', 'Pay power tomorrow !')
        p.press('#tTitle', 'Enter')
        habit, task = self.state()['items']
        self.assertEqual((habit['kind'], habit['target']), ('habit', 3))
        self.assertEqual((task['pri'], task['due']), (1, '2026-07-02'))
        p.click('#taskList .star')
        p.click('#focusCard .tbtn')
        p.click('#shForm .danger')
        self.assertEqual(len(self.state()['items']), 1)
        p.click('#toastBtn')
        self.assertIn('Pay power', p.inner_text('#focusCard'))

    def add_workout(self, title):
        p = self.page
        p.fill('#tTitle', title)
        p.click('#optBtn')
        p.select_option('#tHabit', index=1)
        self.assertIn('Gym', p.inner_text('#qaText'))
        p.press('#tTitle', 'Enter')
        self.assertEqual(p.input_value('#tHabit'), '')

    def start_gym(self):
        self.page.click('#clearEx')
        self.page.fill('#tTitle', 'Gym 4x a week')
        self.page.press('#tTitle', 'Enter')

    def test_four_workouts_meet_weekly_target(self):
        p = self.page
        self.start_gym()
        for day in range(1, 5):
            p.clock.set_fixed_time(f'2026-07-0{day}T00:00:00Z')
            p.reload()
            self.add_workout(f'Workout {day} today weekly')
            p.click('#taskList .check')
            self.assertEqual(len(self.state()['items'][0]['log']), day)
            self.assertEqual(p.evaluate('__cr.reviewData().total'), day)
        p.reload()
        self.assertEqual(p.evaluate('__cr.reviewData().reached'), 1)
        self.assertEqual(self.state()['items'][1]['habitId'], self.state()['items'][0]['id'])
        p.click('[data-tab=habits]')
        self.assertIn('4 so far', p.inner_text('#habitList'))

    def test_two_tasks_share_one_day_until_last_undo(self):
        p = self.page
        self.start_gym()
        self.add_workout('Upper body weekly')
        self.add_workout('Lower body weekly')
        p.click('#taskList .star')
        p.click('#focusCard .check')
        p.click('[data-tab=week]')
        p.click('#days .check')
        p.reload()
        self.assertEqual(self.state()['items'][0]['log'], {'2026-07-01': 1})
        p.click('#focusCard .check')
        self.assertEqual(self.state()['items'][0]['log'], {'2026-07-01': 1})
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['items'][0]['log'], {})

    def test_edit_link_and_preserve_manual_days(self):
        p = self.page
        self.start_gym()
        p.fill('#tTitle', 'Training')
        p.press('#tTitle', 'Enter')
        p.click('#taskList .tbtn')
        p.select_option('#e_habit', index=1)
        p.click('#shForm [type=submit]')
        p.click('#taskList .star')
        p.click('[data-tab=habits]')
        p.click('.dayb.today')
        p.click('[data-tab=today]')
        p.click('#focusCard .check')
        p.click('#focusCard .check')
        self.assertEqual(self.state()['items'][0]['log'], {'2026-07-01': 1})
        p.click('[data-tab=habits]')
        p.click('.dayb.today')
        p.click('[data-tab=today]')
        p.click('#focusCard .check')
        self.assertEqual(self.state()['items'][0]['skip'], {})
        p.click('#focusCard .tbtn')
        p.select_option('#e_habit', '')
        p.click('#shForm [type=submit]')
        p.click('#focusCard .check')
        self.assertEqual(self.state()['items'][0]['skip'], {'2026-07-01': 1})
        self.assertEqual(self.state()['items'][0]['log'], {})

    def test_linked_save_failure_and_backup_round_trip(self):
        p = self.page
        self.start_gym()
        self.add_workout('Gym training weekly')
        before = self.state()
        p.evaluate("""() => {Storage.prototype.setItem = () => {throw Error('Full')}}""")
        p.click('#taskList .check')
        self.assertEqual(self.state(), before)
        self.assertEqual(p.evaluate('__cr.items()'), before['items'])
        p.reload()
        p.click('#taskList .check')
        snapshot = self.state()
        p.click('[data-tab=more]')
        p.fill('#impText', json.dumps(dict(app='control-room', version=2,
                                            items=snapshot['items'], hist=snapshot['hist'])))
        p.click('#impBtn')
        p.click('#impBtn')
        self.assertEqual(self.state()['items'], snapshot['items'])
        p.click('[data-tab=today]')
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['items'][0]['log'], {})

    def add_bill(self, amount='120.01', due='2026-07-29', every='month', title='Power'):
        p = self.page
        p.click('[data-tab=bills]')
        p.fill('#bTitle', title)
        p.fill('#bAmount', amount)
        p.select_option('#bEvery', every)
        p.fill('#bDue', due)
        p.click('#billForm button')

    def create_transfer_task(self, date=None):
        p = self.page
        p.get_by_text('Create transfer task', exact=True).first.click()
        if date:
            p.fill('#e_due', date)
        p.click('#shForm [type=submit]')

    def test_weekly_plan_and_reset_on_payment(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill()
        self.create_transfer_task()
        for day, amount in [(1, '30.01'), (8, '30.00'), (15, '30.00'), (22, '30.00')]:
            p.clock.set_fixed_time(f'2026-07-{day:02}T00:00:00Z')
            p.reload()
            p.click('#taskList .check')
            self.assertEqual(p.input_value('#transferAmount'), amount)
            p.click('#shForm [type=submit]')
        bill, task = self.state()['items']
        self.assertEqual(sum(x['cents'] for x in bill['transfers']), 12001)
        self.assertFalse(bill['paid'])
        self.assertEqual(task['repeat'], 'weekly')
        self.assertEqual(p.locator('#taskList .scheduled').count(), 0)
        p.click('[data-tab=bills]')
        self.assertIn('Fully funded', p.inner_text('.fund'))
        p.get_by_text('Mark paid', exact=True).click()
        bill, task = self.state()['items']
        self.assertEqual(bill['due'], '2026-08-29')
        self.assertEqual(bill['transfers'], [])
        self.assertEqual(task['billId'], bill['id'])
        self.assertIn('weekly', p.inner_text('.schedule').lower())

    def test_calendar_months_and_one_time_deadlines(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('100.01', '2026-10-01', 'quarter', 'Quarterly')
        self.add_bill('1200', '2027-07-01', 'year', 'Insurance')
        self.add_bill('87', '2026-07-01', '', 'One time')
        self.add_bill('23', '2026-06-15', '', 'Overdue')
        self.add_bill('59.99', '2026-07-31', 'month', 'Subscription')
        for title, slots, first in [('Quarterly', 3, '33.34'), ('Insurance', 12, '100.00'),
                                    ('One time', 1, '87.00'), ('Overdue', 1, '23.00'),
                                    ('Subscription', 5, '12.00')]:
            card = p.locator('.bill').filter(has_text=title)
            self.assertEqual(card.locator('.schedule .line').count(), slots)
            self.assertIn(first, card.locator('.schedule summary').inner_text())
        p.clock.set_fixed_time('2027-01-31T00:00:00Z')
        p.reload()
        self.add_bill('600', '2027-04-30', '', 'Trip')
        trip = p.locator('.bill').filter(has_text='Trip')
        trip.locator('.schedule summary').click()
        rows = trip.locator('.schedule .line').all_inner_texts()
        self.assertEqual(len(rows), 3)
        self.assertIn('28 Feb', rows[1])
        self.assertIn('31 Mar', rows[2])

    def test_link_existing_task_missed_date_partial_and_undo(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('120', '2026-07-29')
        p.click('[data-tab=today]')
        p.fill('#tTitle', 'Save for power')
        p.press('#tTitle', 'Enter')
        p.click('#taskList .tbtn')
        p.select_option('#e_bill', index=1)
        p.click('#shForm [type=submit]')
        p.clock.set_fixed_time('2026-07-09T00:00:00Z')
        p.reload()
        p.click('#taskList .check')
        self.assertEqual(p.input_value('#transferAmount'), '40.00')
        p.fill('#transferAmount', '120.01')
        p.click('#shForm [type=submit]')
        self.assertEqual(self.state()['items'][0]['transfers'], [])
        p.fill('#transferAmount', '20.01')
        p.click('#shForm [type=submit]')
        p.reload()
        self.assertIn('99.99 left', p.inner_text('#taskList'))
        p.click('[data-tab=bills]')
        self.assertIn('50.00', p.inner_text('.schedule summary'))
        p.get_by_text('Undo transfer', exact=True).click()
        bill, task = self.state()['items']
        self.assertEqual(bill['transfers'], [])
        self.assertEqual(task['due'], '2026-07-01')

    def test_quick_link_and_failure_is_atomic(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('300', '2026-10-01', 'quarter')
        p.click('[data-tab=today]')
        p.fill('#tTitle', 'Set aside')
        p.click('#optBtn')
        p.select_option('#tBill', index=1)
        self.assertIn('100.00', p.inner_text('#transferPreview'))
        p.press('#tTitle', 'Enter')
        original = self.state()
        self.assertEqual(original['items'][1]['repeat'], 'monthly')
        p.click('[data-tab=week]')
        p.click('#days .check')
        p.evaluate("""() => {Storage.prototype.setItem = () => {throw Error('Full')}}""")
        p.click('#shForm [type=submit]')
        self.assertEqual(self.state(), original)
        self.assertEqual(p.evaluate('__cr.items()'), original['items'])
        self.assertTrue(p.locator('#transferAmount').is_visible())

    def test_transfer_backup_relink_and_month_end(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('100', '2026-10-31', 'quarter')
        self.create_transfer_task('2026-07-31')
        p.clock.set_fixed_time('2026-07-31T00:00:00Z')
        p.reload()
        p.click('#taskList .check')
        self.assertEqual(p.input_value('#transferAmount'), '33.34')
        p.click('#shForm [type=submit]')
        original = self.state()
        self.assertEqual(original['items'][1]['due'], '2026-08-31')
        p.click('[data-tab=more]')
        p.fill('#impText', json.dumps(dict(app='control-room', version=2,
                                            items=original['items'], hist=original['hist'])))
        p.click('#impBtn')
        p.click('#impBtn')
        self.assertEqual(self.state()['items'], original['items'])
        p.click('[data-tab=bills]')
        self.assertIn('66.66 left', p.inner_text('.fund'))
        p.get_by_text('Edit task', exact=True).click()
        p.select_option('#e_bill', '')
        p.click('#shForm [type=submit]')
        p.click('[data-tab=today]')
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['items'][0]['transfers'], [])
        self.assertEqual(self.state()['items'][1]['billId'], '')
