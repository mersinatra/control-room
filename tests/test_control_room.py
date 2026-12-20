"""Run with python -m unittest discover -s tests -v after installing Playwright
(python -m pip install 'playwright>=1.45' && python -m playwright install chromium).
Set CHROMIUM_PATH to use a specific browser binary, or to '' for Playwright's download.
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        if self.path.startswith('/upgrade/'):
            self.send_header('Cache-Control', 'public, max-age=600')
        super().end_headers()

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
        cls.public = public
        handler = partial(Handler, directory=tmp.name)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.url = f'http://127.0.0.1:{server.server_port}/control-room/'
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        # CHROMIUM_PATH overrides the browser; set it to '' to use Playwright's own download.
        chromium = os.environ['CHROMIUM_PATH'] if 'CHROMIUM_PATH' in os.environ else shutil.which('chromium')
        cls.browser = driver.chromium.launch(executable_path=chromium or None)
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

    def test_install_fetches_fresh_layout_despite_cached_html(self):
        p = self.page
        # Prime normal browser caching with a previous deployment at the same URL.
        upgrade = self.public.parent / 'upgrade'
        shutil.copytree(self.public, upgrade)
        (upgrade / 'index.html').write_text('<title>Previous layout</title>')
        p.goto(self.url.replace('/control-room/', '/upgrade/'))
        self.assertEqual(p.title(), 'Previous layout')
        shutil.copyfile(self.public / 'index.html', upgrade / 'index.html')
        p.evaluate("navigator.serviceWorker.register('./sw.js').then(() => true)")
        p.wait_for_function('!!navigator.serviceWorker.controller')
        p.context.set_offline(True)
        p.reload()
        self.assertEqual(p.title(), 'Control Room')
        p.click('[data-tab=bills]')
        self.assertTrue(p.is_visible('#addBill'))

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
                    self.assertEqual(p.locator('#filterArea option').count(), 7)
                    self.assertLess(p.locator('.hero').bounding_box()['height'], 60)
                    self.assertFalse(p.locator('.legend').count())
                if tab == 'bills':
                    self.assertEqual(p.inner_text('h1'), 'Bills')
                    self.assertFalse(p.is_visible('#e_due'))
                    p.click('#addBill')
                    self.assertTrue(p.locator('#e_due').evaluate('''el => {
                        const date = el.getBoundingClientRect()
                        const form = el.form.getBoundingClientRect()
                        return date.right <= form.right + 1 && date.left >= form.left - 1
                    }'''))
                    p.keyboard.press('Escape')

    def test_quiet_task_rows_filter_and_upcoming_groups(self):
        p = self.page
        rows = [('Gym', 1, 'health'), ('Late', 0, 'home'), ('Soon', 2, 'home'),
                ('Friday', 3, 'health'), ('Weekend', 5, 'work'), ('Next week', 6, 'work')]
        items = [dict(id=str(i), title=title, kind='task', area=area, pri=1,
                      due=f'2026-07-{day:02}' if day else '2026-06-30')
                 for i, (title, day, area) in enumerate(rows)]
        items[0].update(repeat='weekly', habitId='gym')
        items[2]['pri'] = 0
        items.append(dict(id='gym', kind='habit', area='health', title='Gym', target=4))
        p.evaluate('items => localStorage.setItem("controlroom.v1",JSON.stringify({items}))', items)
        p.reload()
        gym = p.locator('#taskList .row').filter(has_text='Gym')
        self.assertEqual(gym.inner_text().count('Gym'), 1)
        self.assertEqual(' '.join(gym.locator('.meta').inner_text().split()), 'Health · Today')
        self.assertEqual(p.inner_text('#taskList').count('!'), 1)
        self.assertIn('Yesterday', p.inner_text('#taskList .warn'))
        self.assertEqual(p.locator('#upcomingGroups .task-name').all_text_contents(),
                         ['Soon', 'Friday', 'Weekend'])
        p.click('.see-all')
        self.assertEqual(p.locator('#upcomingGroups h3').all_inner_texts(),
                         ['Tomorrow', 'This week', 'Later'])
        self.assertEqual(p.locator('#upcomingGroups .row').count(), 4)
        p.click('.see-all')
        self.assertEqual(p.locator('#upcomingGroups .row').count(), 3)
        p.select_option('#filterArea', 'health')
        self.assertEqual(p.inner_text('#heroBig'), '0 of 1 done')
        self.assertEqual(p.locator('#taskList .task-name').all_text_contents(), ['Gym', 'Friday'])
        gym.locator('.check').click()
        self.assertEqual(p.inner_text('#heroBig'), '1 of 1 done')
        self.assertEqual(self.state()['items'][-1]['log'], {'2026-07-01': 1})
        p.click('[data-mode=week]')
        self.assertEqual(p.inner_text('#heroBig'), '1 action')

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
        p.click('#addBill')
        p.fill('#e_title', title)
        p.fill('#e_amount', amount)
        p.select_option('#e_every', every)
        p.fill('#e_due', due)
        p.click('#shForm [type=submit]')

    def bill_menu(self, title=None):
        cards = self.page.locator('.bill')
        if title:
            cards = cards.filter(has=self.page.get_by_role('heading', name=title, exact=True))
        cards.first.locator('.bill-more').click()
        return self.page.locator('#shForm')

    def create_transfer_task(self, date=None):
        p = self.page
        self.bill_menu()
        p.get_by_text('Create transfer task', exact=True).first.click()
        if date:
            p.fill('#e_due', date)
        p.click('#shForm [type=submit]')

    def test_bill_countdown_uses_calendar_days_and_rolls_over(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('45', '2026-07-04', 'month', 'Power')
        for day, label in [(1, 'Due 4 Jul (3 days left)'), (2, 'Due 4 Jul (2 days left)'),
                           (3, 'Due tomorrow'), (4, 'Due today'),
                           (5, '1 day overdue'), (6, '2 days overdue')]:
            p.clock.set_fixed_time(f'2026-07-{day:02}T00:00:00Z')
            p.reload()
            self.assertEqual(p.inner_text('#taskList .mini .due'), label)
            p.click('[data-tab=bills]')
            self.assertEqual(p.inner_text('.bill .due'), label)
        self.bill_menu().get_by_text('Mark paid', exact=True).click()
        self.assertEqual(p.inner_text('.bill .due'), 'Due 4 Aug (29 days left)')
        self.assertEqual(p.locator('.bill .warn').count(), 0)

    def test_bill_urgency_menu_and_navigation(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('100', '2026-07-05', 'month', 'Later')
        self.add_bill('200', '2026-07-04', 'month', 'Soon')
        self.add_bill('10', '2026-06-30', '', 'Late')
        self.assertEqual(p.locator('.bill h2').all_inner_texts(), ['Late', 'Soon', 'Later'])
        self.assertEqual(p.locator('.bill .warn').count(), 2)
        self.assertFalse(p.locator('.bill progress').count())
        self.assertFalse(p.is_visible('#e_due'))
        for card in p.locator('.bill').all():
            self.assertEqual(card.locator('button').count(), 2)
            self.assertEqual(card.locator('.btn').inner_text(), 'Log transfer')
        p.click('[data-tab=today]')
        p.locator('#taskList .mini .tbtn').filter(has_text='Soon').click()
        self.assertEqual(p.inner_text('h1'), 'Bills')
        self.assertEqual(p.evaluate('document.activeElement.getAttribute("aria-label")'),
                         'More options for Soon')
        p.keyboard.press('Enter')
        p.keyboard.press('Tab')
        self.assertEqual(p.evaluate('document.activeElement.textContent'), 'Mark paid')
        self.assertIn('Add alert', p.inner_text('#shForm'))
        p.get_by_text('Edit bill', exact=True).click()
        p.fill('#e_due', '2026-08-02')
        p.click('#shForm [type=submit]')
        self.assertEqual(p.locator('.bill h2').all_inner_texts(), ['Late', 'Later', 'Soon'])
        self.assertEqual(p.evaluate('document.activeElement.getAttribute("aria-label")'),
                         'More options for Soon')

    def test_unlinked_transfer_log_reload_undo_and_task_link(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('17.99', '2026-07-31')
        p.get_by_text('Log transfer', exact=True).click()
        self.assertEqual(p.input_value('#transferAmount'), '4.16')
        p.fill('#transferAmount', '5')
        p.click('#shForm [type=submit]')
        self.assertIn('Logged today', p.inner_text('.bill'))
        self.assertEqual(len(self.state()['items']), 1)
        self.assertEqual(self.state()['hist'], [])
        p.reload()
        p.click('[data-tab=bills]')
        self.assertIn('12.99 left', p.inner_text('.fund'))
        self.assertEqual(p.locator('.bill .btn').count(), 0)
        menu = self.bill_menu()
        self.assertIn('Transfers recorded (1)', menu.inner_text())
        menu.get_by_text('Undo transfer', exact=True).click()
        self.assertIn('17.99 left', p.inner_text('.fund'))
        p.get_by_text('Log transfer', exact=True).click()
        p.click('#shForm [type=submit]')
        self.create_transfer_task()
        bill, task = self.state()['items']
        self.assertEqual(task['due'], '2026-07-08')
        self.assertEqual(task['billId'], bill['id'])
        self.assertEqual(len(bill['transfers']), 1)

    def test_fixed_weekly_transfers_and_surplus_after_payment(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('17.99', '2026-07-31')
        self.create_transfer_task()
        for day in (1, 8, 15, 22, 29):
            p.clock.set_fixed_time(f'2026-07-{day:02}T00:00:00Z')
            p.reload()
            p.click('#taskList .check')
            self.assertEqual(p.input_value('#transferAmount'), '4.16')
            p.click('#shForm [type=submit]')
        bill, task = self.state()['items']
        self.assertEqual(sum(x['cents'] for x in bill['transfers']), 2080)
        self.assertFalse(bill['paid'])
        self.assertEqual(task['repeat'], 'weekly')
        p.click('[data-tab=bills]')
        self.assertIn('2.81 extra', p.inner_text('.fund'))
        self.assertIn('4.16', p.inner_text('#weeklyTotal'))
        self.bill_menu().get_by_text('Mark paid', exact=True).click()
        bill, task = self.state()['items']
        self.assertEqual(bill['due'], '2026-08-31')
        self.assertEqual(bill['carry'], 281)
        self.assertEqual(task['due'], '2026-08-05')
        self.assertEqual(bill['transfers'], [])
        self.assertEqual(task['billId'], bill['id'])
        self.assertIn('weekly', p.inner_text('.rate').lower())
        p.click('#toastBtn')
        self.assertEqual(len(self.state()['items'][0]['transfers']), 5)
        self.bill_menu().get_by_text('Mark paid', exact=True).click()
        p.reload()
        p.click('[data-tab=bills]')
        self.assertIn('2.81 saved', p.inner_text('.fund'))
        self.assertIn('15.18 left', p.inner_text('.fund'))
        self.assertIn('4.16', self.bill_menu().locator('.schedule summary').inner_text())

    def test_calendar_months_and_one_time_deadlines(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('100.01', '2026-10-01', 'quarter', 'Quarterly')
        self.add_bill('1200', '2027-07-01', 'year', 'Insurance')
        self.add_bill('87', '2026-07-01', '', 'One time')
        self.add_bill('23', '2026-06-15', '', 'Overdue')
        self.add_bill('59.99', '2026-07-31', 'month', 'Subscription')
        for title, slots, first in [('Quarterly', 14, '7.70'), ('Insurance', 53, '23.08'),
                                    ('One time', 0, '87.00'), ('Overdue', 0, '23.00'),
                                    ('Subscription', 5, '13.85')]:
            card = self.bill_menu(title)
            self.assertEqual(card.locator('.schedule .line').count(), slots)
            self.assertIn(first, card.locator('.schedule summary').inner_text())
            p.keyboard.press('Escape')
        p.clock.set_fixed_time('2027-01-31T00:00:00Z')
        p.reload()
        self.add_bill('600', '2027-04-30', '', 'Trip')
        trip = self.bill_menu('Trip')
        trip.locator('.schedule summary').click()
        rows = trip.locator('.schedule .line').all_inner_texts()
        self.assertEqual(len(rows), 13)
        self.assertIn('28 Feb', rows[4])
        self.assertIn('7 Mar', rows[5])
        self.assertIn('46.08', rows[-1])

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
        self.assertEqual(p.input_value('#transferAmount'), '27.70')
        p.fill('#transferAmount', '0')
        p.click('#shForm [type=submit]')
        self.assertEqual(self.state()['items'][0]['transfers'], [])
        p.fill('#transferAmount', '20.01')
        p.click('#shForm [type=submit]')
        p.reload()
        self.assertNotIn('99.99 left', p.inner_text('#taskList'))
        p.locator('#taskList .tbtn').first.click()
        self.assertIn('99.99 left', p.locator('#e_bill option:checked').inner_text())
        p.keyboard.press('Escape')
        p.click('[data-tab=bills]')
        self.assertIn('99.99 left', p.inner_text('.fund'))
        self.assertIn('44.59 extra', p.inner_text('.rate .gap'))
        self.assertIn('27.70', self.bill_menu().locator('.schedule summary').inner_text())
        self.assertIn('44.59 extra', p.inner_text('#weeklyGap'))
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
        self.assertIn('23.08', p.inner_text('#transferPreview'))
        p.press('#tTitle', 'Enter')
        original = self.state()
        self.assertEqual(original['items'][1]['repeat'], 'weekly')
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
        self.assertEqual(p.input_value('#transferAmount'), '7.70')
        p.click('#shForm [type=submit]')
        original = self.state()
        self.assertEqual(original['items'][1]['due'], '2026-08-07')
        p.click('[data-tab=more]')
        p.fill('#impText', json.dumps(dict(app='control-room', version=2,
                                            items=original['items'], hist=original['hist'])))
        p.click('#impBtn')
        p.click('#impBtn')
        self.assertEqual(self.state()['items'], original['items'])
        p.click('[data-tab=bills]')
        self.assertIn('92.30 left', p.inner_text('.fund'))
        self.bill_menu().get_by_text('Edit task', exact=True).click()
        p.select_option('#e_bill', '')
        p.click('#shForm [type=submit]')
        p.click('[data-tab=today]')
        p.click('#taskList summary')
        p.click('#taskList .done .check')
        self.assertEqual(self.state()['items'][0]['transfers'], [])
        self.assertEqual(self.state()['items'][1]['billId'], '')

    def test_weekly_total_excludes_examples_and_sums_rounded_rates(self):
        p = self.page
        self.add_bill('17.99', '2026-07-31', 'month', 'Stream')
        self.add_bill('51.85', '2026-10-01', 'quarter', 'Rego')
        self.add_bill('1200', '2027-07-01', 'year', 'Insurance')
        self.assertIn('31.23', p.inner_text('#weeklyTotal'))
        self.assertIn('17.99', p.text_content('#billTotal'))
        p.click('#weeklyDetails summary')
        rows = p.locator('#weeklySplit .line').all_inner_texts()
        self.assertEqual(len(rows), 3)
        for row, rate in zip(rows, ['4.16', '3.99', '23.08']):
            self.assertIn(rate, row)

    def test_one_off_due_today_stays_out_of_weekly_total(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('87', '2026-07-01', '', 'One time')
        self.add_bill('17.99', '2026-07-31', 'month', 'Stream')
        self.assertIn('4.16', p.inner_text('#weeklyTotal'))
        self.assertIn('87.00 extra', p.inner_text('#weeklyGap'))
        self.assertEqual(p.locator('#weeklySplit .line').count(), 1)
        self.assertIn('One-off', self.bill_menu('One time').locator('.schedule summary').inner_text())

    def test_one_off_uses_selected_first_payday_then_stays_fixed(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('30', '2026-07-22', '', 'Trip')
        self.assertIn('10.00', p.inner_text('#weeklyTotal'))
        self.create_transfer_task('2026-07-08')
        self.assertIn('15.00', p.inner_text('#weeklyTotal'))
        p.clock.set_fixed_time('2026-07-17T00:00:00Z')
        p.reload()
        p.click('[data-tab=bills]')
        self.assertIn('15.00', p.inner_text('#weeklyTotal'))
        self.assertIn('15.00 extra', p.inner_text('#weeklyGap'))

    def test_keep_edited_example_with_linked_task(self):
        p = self.page
        p.click('[data-tab=bills]')
        self.create_transfer_task()
        self.bill_menu('Streaming subscription').get_by_text('Edit bill', exact=True).click()
        p.fill('#e_title', 'My subscription')
        p.click('#shForm [type=submit]')
        self.assertIn('4.16', p.inner_text('#weeklyTotal'))
        p.click('[data-tab=today]')
        p.click('#clearEx')
        bill, task = self.state()['items']
        self.assertEqual(bill['title'], 'My subscription')
        self.assertEqual(task['billId'], bill['id'])

    def test_temporary_one_off_stops_exactly_at_target(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill('10', '2026-07-22', '', 'Trip')
        self.create_transfer_task()
        for day, transfer in [(1, '3.34'), (8, '3.34'), (15, '3.32')]:
            p.clock.set_fixed_time(f'2026-07-{day:02}T00:00:00Z')
            p.reload()
            p.click('[data-tab=bills]')
            self.assertIn(transfer, p.inner_text('#weeklyTotal'))
            p.get_by_text('Log transfer', exact=True).click()
            self.assertEqual(p.input_value('#transferAmount'), transfer)
            if day == 15:
                p.fill('#transferAmount', '3.33')
                p.click('#shForm [type=submit]')
                self.assertEqual(len(self.state()['items'][0]['transfers']), 2)
                p.fill('#transferAmount', transfer)
            p.click('#shForm [type=submit]')
        self.assertIn('Fully funded', p.inner_text('.fund'))
        self.assertIn('0.00', p.inner_text('#weeklyTotal'))
        self.assertEqual(self.bill_menu().locator('.schedule').count(), 0)
        self.assertFalse(self.state()['items'][0]['paid'])

    def test_preview_backup_keeps_transfers_habits_and_unrelated_tasks(self):
        p = self.page
        transfer = dict(day='2026-06-30', taskId='t', cents=1923)
        items = [
            dict(kind='renewal', id='r', title='Rego', amount=100, every='quarter',
                 due='2026-09-30', transfers=[transfer]),
            dict(kind='habit', id='h', title='Review', log={'2026-06-30': 1}),
            dict(kind='task', id='t', title='Transfer', billId='r', habitId='h',
                 repeat='monthly', lastDone='2026-06-30', due='2026-07-30'),
            dict(kind='task', id='other', title='Unrelated', repeat='monthly', due='2026-07-30')
        ]
        p.click('[data-tab=more]')
        p.fill('#impText', json.dumps(dict(app='control-room', version=2, items=items, hist=[])))
        p.click('#impBtn')
        p.click('#impBtn')
        p.reload()
        bill, habit, task, other = p.evaluate('__cr.items()')
        self.assertEqual(bill['transfers'], [transfer])
        self.assertEqual(task['habitId'], habit['id'])
        self.assertEqual(habit['log'], {'2026-06-30': 1})
        self.assertEqual((task['repeat'], task['due']), ('weekly', '2026-07-07'))
        self.assertEqual((other['repeat'], other['due']), ('monthly', '2026-07-30'))
        p.click('[data-tab=bills]')
        self.assertIn('80.77 left', p.inner_text('.fund'))

    def test_transfer_dialog_and_save_restore_focus(self):
        p = self.page
        p.click('#clearEx')
        self.add_bill()
        self.create_transfer_task()
        self.assertTrue(p.evaluate("document.activeElement.matches('.bill-more')"))
        p.get_by_text('Log transfer', exact=True).click()
        self.assertEqual(p.evaluate('document.activeElement.id'), 'transferAmount')
        p.keyboard.press('Shift+Tab')
        self.assertEqual(p.evaluate('document.activeElement.textContent'), 'Record transfer')
        p.keyboard.press('Tab')
        self.assertEqual(p.evaluate('document.activeElement.id'), 'transferAmount')
        p.keyboard.press('Escape')
        self.assertEqual(p.evaluate('document.activeElement.textContent'), 'Log transfer')
        p.keyboard.press('Enter')
        p.click('#shForm [type=submit]')
        self.assertTrue(p.evaluate("document.activeElement.matches('.bill-more')"))
        self.assertFalse(p.evaluate("document.querySelector('.app').inert"))

    def test_single_main_landmark_and_labelled_tabpanels(self):
        p = self.page
        self.assertEqual(p.locator('main').count(), 1)
        for tab in p.locator('[role=tab]').all():
            panel = p.locator('#' + tab.get_attribute('aria-controls'))
            self.assertEqual(panel.get_attribute('aria-labelledby'), tab.get_attribute('id'))

    def test_tabs_arrow_home_end_keys_use_roving_tabindex(self):
        p = self.page
        p.focus('[data-tab=today]')
        p.keyboard.press('ArrowRight')
        self.assertEqual(p.get_attribute('[data-tab=week]', 'aria-selected'), 'true')
        self.assertEqual(p.evaluate('document.activeElement.dataset.tab'), 'week')
        self.assertEqual(p.get_attribute('[data-tab=today]', 'tabindex'), '-1')
        self.assertEqual(p.get_attribute('[data-tab=week]', 'tabindex'), '0')
        p.keyboard.press('End')
        self.assertEqual(p.evaluate('document.activeElement.dataset.tab'), 'more')
        p.keyboard.press('ArrowRight')
        self.assertEqual(p.evaluate('document.activeElement.dataset.tab'), 'today')
        p.keyboard.press('ArrowLeft')
        self.assertEqual(p.evaluate('document.activeElement.dataset.tab'), 'more')
        p.keyboard.press('Home')
        self.assertEqual(p.evaluate('document.activeElement.dataset.tab'), 'today')
        self.assertTrue(p.is_visible('#v-today'))

    def test_editor_sheet_traps_focus_and_restores_it(self):
        p = self.page
        p.click('#taskList .tbtn')
        self.assertTrue(p.evaluate("document.querySelector('.app').inert"))
        self.assertTrue(p.evaluate("document.querySelector('nav.tabs').inert"))
        p.wait_for_function("document.querySelector('#sheet').contains(document.activeElement)")
        for _ in range(12):
            p.keyboard.press('Tab')
            self.assertTrue(p.evaluate("document.querySelector('#sheet').contains(document.activeElement)"))
        p.keyboard.press('Escape')
        self.assertFalse(p.evaluate("document.querySelector('.app').inert"))
        self.assertEqual(p.evaluate('document.activeElement.className'), 'tbtn')

    def test_pin_lock_keyboard_entry_and_focus(self):
        p = self.page
        p.click('[data-tab=more]')
        p.fill('#pinNew', '1234')
        p.click('#pinSet')
        self.assertIn('PIN is on', p.inner_text('#pinNote'))
        p.reload()
        self.assertTrue(p.evaluate("document.body.classList.contains('locked')"))
        self.assertTrue(p.evaluate("document.querySelector('#lock').contains(document.activeElement)"))
        for digit in '1111':
            p.keyboard.press(digit)
        self.assertEqual(p.inner_text('#lockMsg'), 'Wrong PIN')
        self.assertTrue(p.evaluate("document.body.classList.contains('locked')"))
        for digit in '12':
            p.keyboard.press(digit)
        p.keyboard.press('Backspace')
        for digit in '234':
            p.keyboard.press(digit)
        p.wait_for_function("!document.body.classList.contains('locked')")
        self.assertFalse(p.evaluate("document.querySelector('.app').inert"))
