import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from bot.config import Friend
from bot.coordinator import Coordinator, Decision, is_acknowledgement, is_duplicate, parse_decision
from bot.friends import cmd_friends, friends_reply
from bot.main import build_application
from bot.providers import AllFailed, BudgetExceeded, RequestBudget, Router
from bot.store import Store
from test_robustness import context, reply, settings


def decision(name='Luca', score=0.9, done=False, allow_followup=False):
    return json.dumps({'done': done, 'allow_followup': allow_followup,
                       'candidates': [] if done else [{'name': name, 'score': score}]})


def team(**kwargs):
    values = dict(friends=[Friend('Luca', '', 'a', 'Practical steps.', role='Practical guide'),
                           Friend('Giulia', '', 'b', 'Check calculations.', role='Analyst')],
                  friends_mode='smart', max_tokens=2048)
    values.update(kwargs)
    return settings(**values)


class DecisionTests(unittest.TestCase):
    def test_strict_json_validation(self):
        expected = Decision(False, {'Luca': 0.9})
        self.assertEqual(parse_decision(decision(), ['Luca']), expected)
        self.assertEqual(parse_decision('```json\n' + decision() + '\n```', ['Luca']), expected)
        self.assertEqual(parse_decision(decision('luca'), ['Luca']), expected)
        self.assertTrue(parse_decision(decision(done=True), ['Luca']).done)
        bad = ['[]', '{}', 'not json', decision('unknown'), decision(score=True),
               decision(score=float('nan')), decision(score=1.1),
               '{"done":false,"allow_followup":"yes","candidates":[]}',
               '{"done":"false","candidates":[]}',
               '{"done":false,"candidates":[{"name":"Luca","score":0.9},{"name":"Luca","score":0.8}]}']
        for text in bad:
            with self.subTest(text=text), self.assertRaises((ValueError, TypeError)):
                parse_decision(text, ['Luca'])

    def test_repeat_penalty_and_threshold(self):
        s = team()
        router = SimpleNamespace(remaining=lambda alias: 0)
        coordinator = Coordinator(s, router, RequestBudget(8))
        ranking = Decision(False, {'Luca': 0.95, 'Giulia': 0.8})
        self.assertEqual(coordinator.select(ranking, s.friends, {'Luca': 1}).name, 'Giulia')
        self.assertIsNone(coordinator.select(Decision(False, {'Luca': 0.2}), s.friends, {}))
        self.assertIsNone(coordinator.select(Decision(True, {'Luca': 1}), s.friends, {}))

    def test_unavailable_models_and_per_friend_cap_are_excluded(self):
        s = team()
        router = SimpleNamespace(remaining=lambda alias: 30 if alias == 'b' else 0)
        coordinator = Coordinator(s, router, RequestBudget(8))
        self.assertEqual([f.name for f in coordinator.eligible({}, 1)], ['Luca'])
        self.assertFalse(coordinator.eligible({'Luca': 1}, 1))

    def test_acknowledgements_do_not_hide_followup_questions(self):
        # Preserve recognition of existing Italian conversations as well as English.
        for text in ('Thanks!', 'Thank you.', 'Got it', 'Grazie!', 'ok', 'Tutto chiaro.', '👍'):
            self.assertTrue(is_acknowledgement(text))
        for text in ('Thanks, but how do I install it?', 'OK, what next?',
                     'Grazie, ma come lo installo?', 'ok e poi?', 'Hello', '?!'):
            self.assertFalse(is_acknowledgement(text))

    def test_deduplication_preserves_substantive_corrections(self):
        self.assertTrue(is_duplicate('Hello, how can I help?', ['HELLO,  HOW CAN I HELP?']))
        self.assertFalse(is_duplicate('The total is not 20.', ['The total is 20.']))
        self.assertFalse(is_duplicate('The total is 21.', ['The total is 20.']))
        self.assertFalse(is_duplicate('The value is -1.', ['The value is 1.']))
        self.assertFalse(is_duplicate('Run docker-compose up.', ['Run docker compose up.']))


class CoordinationFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(':memory:')
        self.addCleanup(self.store.close)

    async def run_turn(self, handler, text='Help me with Docker', s=None):
        s = s or team()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            router = Router(s, client)
            update, ctx = context(s, self.store, router)
            update.message.text = text
            await friends_reply(update, ctx)
            return update, ctx

    async def test_complete_answer_stops_without_forcing_every_friend(self):
        requests = []
        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            outputs = [decision('Luca'), 'Run docker compose version.', decision(done=True)]
            return reply(outputs[len(requests) - 1])
        update, _ = await self.run_turn(handler)
        self.assertEqual(len(requests), 2)
        update.message.reply_text.assert_awaited_once_with(' Luca: Run docker compose version.')
        self.assertEqual(requests[1]['messages'][-1]['content'], 'Help me with Docker')
        self.assertEqual(self.store.g_history(1, 20)[-1][0], 'Luca')

    async def test_second_speaker_can_add_a_correction(self):
        requests = []
        outputs = [decision('Luca', allow_followup=True), 'The total is 20.', decision('Giulia', allow_followup=True), 'I checked again: the total is 21.']
        def handler(request):
            requests.append(json.loads(request.content))
            return reply(outputs[len(requests) - 1])
        update, _ = await self.run_turn(handler, 'Check the total')
        self.assertEqual(len(requests), 4)
        self.assertEqual(update.message.reply_text.await_count, 2)
        self.assertEqual([row[0] for row in self.store.g_history(1, 20)[1:]], ['Luca', 'Giulia'])
        planning_context = requests[2]['messages']
        self.assertTrue(any('The total is 20.' in m['content'] for m in planning_context))
        self.assertTrue(all(body['messages'][-1]['content'] == 'Check the total' for body in requests))

    async def test_silence_on_acknowledgement_costs_no_requests(self):
        update, _ = await self.run_turn(lambda r: self.fail('No HTTP expected'), 'Thanks!')
        update.message.reply_text.assert_not_awaited()
        self.assertEqual(len(self.store.g_history(1, 20)), 1)

    async def test_intentional_silence_is_respected_without_an_error_message(self):
        calls = []
        def handler(request):
            calls.append(request)
            return reply(decision(done=True))
        update, _ = await self.run_turn(handler, 'Do not reply to this message.')
        self.assertEqual(len(calls), 1)
        update.message.reply_text.assert_not_awaited()

    async def test_direct_mention_bypasses_planning(self):
        calls = []
        def handler(request):
            calls.append(json.loads(request.content))
            return reply('Here is the check.')
        update, _ = await self.run_turn(handler, '@Giulia check this calculation')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['model'], 'b')
        self.assertEqual(update.message.reply_text.await_count, 1)

    async def test_invalid_planning_result_falls_back_to_one_answer(self):
        calls = []
        def handler(request):
            calls.append(request)
            return reply('invalid JSON') if len(calls) == 1 else reply('Here is the first step.')
        with self.assertLogs('coordinator', level='WARNING'):
            update, _ = await self.run_turn(handler)
        self.assertEqual(len(calls), 2)
        self.assertEqual(update.message.reply_text.await_count, 1)

    async def test_single_request_budget_reserves_answer_and_skips_planning(self):
        calls = []
        def handler(request):
            calls.append(json.loads(request.content))
            return reply('Direct answer.')
        update, _ = await self.run_turn(handler, s=team(friends_max_requests=1))
        self.assertEqual(len(calls), 1)
        self.assertEqual(update.message.reply_text.await_count, 1)
        self.assertNotIn('You coordinate a personal team', calls[0]['messages'][0]['content'])

    async def test_failed_calls_count_toward_hard_budget(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(503)
        with self.assertLogs('coordinator', level='WARNING'):
            update, _ = await self.run_turn(handler, s=team(friends_max_requests=2))
        self.assertEqual(len(calls), 2)
        self.assertIn('could not reply', update.message.reply_text.call_args.args[0])

    async def test_duplicate_contribution_is_not_posted_or_saved(self):
        calls = []
        outputs = [decision('Luca', allow_followup=True), 'This is the result.', decision('Giulia'), 'This is the result.']
        def handler(request):
            calls.append(request)
            return reply(outputs[len(calls) - 1])
        update, _ = await self.run_turn(handler)
        self.assertEqual(len(calls), 4)
        self.assertEqual(update.message.reply_text.await_count, 1)
        self.assertEqual(len(self.store.g_history(1, 20)), 2)

    async def test_mode_switches_are_persisted_per_chat_and_require_authorization(self):
        s = team()
        update, ctx = context(s, self.store, None)
        ctx.args = ['tutti']
        await cmd_friends(update, ctx)
        self.assertEqual(self.store.get_pref(1, 'friends_mode'), 'all')
        self.assertEqual(self.store.get_pref(1, 'friends'), 'on')
        ctx.args = ['smart']
        await cmd_friends(update, ctx)
        self.assertEqual(self.store.get_pref(1, 'friends_mode'), 'smart')
        update.effective_user.id = 2
        ctx.args = ['off']
        await cmd_friends(update, ctx)
        self.assertEqual(self.store.get_pref(1, 'friends'), 'on')

    async def test_english_and_legacy_commands_share_behavior(self):
        s = team()
        app = build_application(s)
        handlers = {command: handler for handler in app.handlers[0]
                    for command in getattr(handler, 'commands', ())}
        update, ctx = context(s, self.store, None)
        for command in ('friends', 'amici'):
            for mode in ('all', 'tutti'):
                ctx.args = [mode]
                await handlers[command].callback(update, ctx)
                self.assertEqual(self.store.get_pref(1, 'friends_mode'), 'all')
            ctx.args = ['smart']
            await handlers[command].callback(update, ctx)
            self.assertEqual(self.store.get_pref(1, 'friends_mode'), 'smart')
        for command in ('rounds', 'giri'):
            ctx.args = ['2']
            await handlers[command].callback(update, ctx)
            self.assertEqual(self.store.get_pref(1, 'rounds'), '2')

    async def test_all_mode_still_uses_hard_request_budget(self):
        calls = []
        def handler(request):
            calls.append(request)
            return reply('Answer.')
        update, _ = await self.run_turn(handler, s=team(friends_mode='all', friends_max_requests=1))
        self.assertEqual(len(calls), 1)
        self.assertEqual(update.message.reply_text.await_count, 1)

    async def test_user_profile_reaches_planner_and_speaker(self):
        calls = []
        outputs = [decision('Giulia'), 'Let us check the assumptions.', decision(done=True)]
        def handler(request):
            body = json.loads(request.content)
            calls.append(body)
            return reply(outputs[len(calls) - 1])
        profile = 'Prefers practical instructions in English.'
        await self.run_turn(handler, s=team(user_preferences=profile))
        self.assertTrue(all(profile in body['messages'][0]['content'] for body in calls))
        self.assertIn('Analyst', calls[1]['messages'][0]['content'])


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_budget_counts_failover_attempts(self):
        attempts = []
        def handler(request):
            attempts.append(request)
            return httpx.Response(400)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            router = Router(settings(), client)
            budget = RequestBudget(2)
            with self.assertRaises(BudgetExceeded):
                await router.complete([{'role': 'user', 'content': 'Question'}], budget=budget)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(budget.used, 2)

    async def test_coordinator_does_not_spend_last_request(self):
        router = SimpleNamespace(remaining=lambda alias: 0, complete=AsyncMock())
        coordinator = Coordinator(team(), router, RequestBudget(1))
        chosen = await coordinator.choose([], 'Question', {}, 1, [])
        self.assertEqual(chosen.name, 'Luca')
        router.complete.assert_not_awaited()
        self.assertIsNone(await coordinator.choose([], 'Question', {}, 1, ['Already answered']))


if __name__ == '__main__':
    unittest.main()
