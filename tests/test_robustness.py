import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from telegram.error import InvalidToken, TelegramError

from bot.config import Friend, Model, Settings, _positive_int, load
from bot.context import ContextTooLong, bounded_messages
from bot.friends import conversation_messages, friends_reply
from bot.main import build_application, on_text
from bot.providers import AllFailed, Router, _retry_after
from bot.store import Store
from bot.telegram_utils import chunks, serialized


def settings(**kwargs):
    values = dict(token='123:dummy', allowed={1}, history=20, max_tokens=100,
                  system='system', show_model=False, db_path=':memory:', friends_mode='all',
                  keys={'groq': 'dummy', 'nvidia': 'dummy'},
                  models={'a': Model('a', 'groq', 'a'), 'b': Model('b', 'groq', 'b'),
                          'c': Model('c', 'nvidia', 'c')}, chain=['a', 'b', 'c'])
    values.update(kwargs)
    return Settings(**values)


def reply(text='OK'):
    return httpx.Response(200, json={'choices': [{'message': {'content': text}}]})


def context(s, st, router):
    message = SimpleNamespace(text='ciao', reply_text=AsyncMock())
    update = SimpleNamespace(message=message, effective_chat=SimpleNamespace(id=1),
                             effective_user=SimpleNamespace(id=1, full_name='Mario', is_bot=False))
    ctx = SimpleNamespace(application=SimpleNamespace(bot_data={'s': s, 'st': st, 'router': router}),
                          bot=SimpleNamespace(send_chat_action=AsyncMock()))
    return update, ctx


class RouterTests(unittest.IsolatedAsyncioTestCase):
    async def run_router(self, handler, s=None, **kwargs):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            router = Router(s or settings(), client)
            result = await router.complete([{'role': 'user', 'content': 'ciao'}], **kwargs)
            return result, router

    async def test_bad_request_does_not_disable_healthy_models(self):
        for code in (400, 413, 422):
            with self.subTest(code=code):
                calls = []
                def handler(request):
                    calls.append(json.loads(request.content)['model'])
                    return httpx.Response(code, json={'error': 'context too long'}) if len(calls) == 1 else reply()
                result, router = await self.run_router(handler)
                self.assertEqual(result, ('OK', 'b'))
                self.assertEqual(router.remaining('a'), 0)

    async def test_unauthorized_skips_other_models_with_same_key(self):
        calls = []
        def handler(request):
            calls.append(json.loads(request.content)['model'])
            return httpx.Response(401) if len(calls) == 1 else reply()
        result, router = await self.run_router(handler)
        self.assertEqual(calls, ['a', 'c'])
        self.assertEqual(result[1], 'c')
        self.assertGreater(router.remaining('b'), 3500)

    async def test_rate_limit_respects_retry_after(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={'Retry-After': '900'}) if len(calls) == 1 else reply()
        _, router = await self.run_router(handler)
        self.assertGreater(router.remaining('a'), 890)
        self.assertEqual(router.remaining('b'), 0)

    async def test_retired_model_is_paused(self):
        for code in (404, 410):
            with self.subTest(code=code):
                calls = []
                def handler(request):
                    calls.append(request)
                    return httpx.Response(code) if len(calls) == 1 else reply()
                result, router = await self.run_router(handler)
                self.assertEqual(result, ('OK', 'b'))
                self.assertGreater(router.remaining('a'), 590)

    async def test_malformed_success_and_network_errors_fail_over(self):
        calls = []
        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ReadTimeout('timeout', request=request)
            if len(calls) == 2:
                return httpx.Response(200, json={'choices': []})
            return reply('<think>nascosto</think>Risposta')
        result, router = await self.run_router(handler)
        self.assertEqual(result, ('Risposta', 'c'))
        self.assertGreater(router.remaining('a'), 0)
        self.assertGreater(router.remaining('b'), 0)

    async def test_strict_never_uses_another_friend(self):
        calls = []
        def handler(request):
            calls.append(json.loads(request.content)['model'])
            return httpx.Response(503)
        with self.assertRaises(AllFailed):
            await self.run_router(handler, preferred='b', strict=True)
        self.assertEqual(calls, ['b'])

    async def test_unknown_strict_model_has_a_useful_error(self):
        with self.assertRaises(AllFailed) as exc:
            await self.run_router(lambda r: self.fail('Nessuna richiesta attesa'), preferred='missing', strict=True)
        self.assertTrue(exc.exception.errors)

    async def test_total_deadline_and_external_cancellation(self):
        entered = asyncio.Event()
        async def slow(request):
            entered.set()
            await asyncio.Event().wait()
        with self.assertRaises(AllFailed):
            await asyncio.wait_for(self.run_router(slow, settings(reply_timeout=0.02)), 1)
        task = asyncio.create_task(self.run_router(slow))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_slow_attempt_times_out_and_next_model_answers(self):
        calls = []
        async def handler(request):
            calls.append(json.loads(request.content)['model'])
            if len(calls) == 1:
                await asyncio.Event().wait()
            return reply()
        result, router = await asyncio.wait_for(self.run_router(handler, settings(request_timeout=0.02)), 1)
        self.assertEqual(result, ('OK', 'b'))
        self.assertGreater(router.remaining('a'), 0)

    async def test_error_log_does_not_include_response_body(self):
        with self.assertLogs('router', level='WARNING') as logs:
            with self.assertRaises(AllFailed):
                await self.run_router(lambda r: httpx.Response(400, text='private-prompt-and-key'), preferred='a', strict=True)
        self.assertNotIn('private-prompt-and-key', ''.join(logs.output))

    async def test_context_limit_applies_before_http(self):
        with self.assertRaises(ContextTooLong):
            await self.run_router(lambda r: self.fail('Nessuna richiesta attesa'), settings(history_chars=2))

    async def test_model_options_are_sent_without_changing_request_limits(self):
        model = Model('a', 'nvidia', 'nvidia/test', extra_body={'chat_template_kwargs': {'enable_thinking': False}})
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body['chat_template_kwargs'], {'enable_thinking': False})
            self.assertEqual(body['max_tokens'], 100)
            self.assertEqual(body['model'], 'nvidia/test')
            return reply()
        result, _ = await self.run_router(handler, settings(models={'a': model}, chain=['a']))
        self.assertEqual(result, ('OK', 'a'))

    async def test_reasoning_only_at_token_limit_does_not_disable_model_or_leak_reasoning(self):
        for content in (None, '<think>private-internal-trace', '<think>private-internal-trace</think>'):
            with self.subTest(content=content):
                calls = []
                def handler(request):
                    calls.append(request)
                    if len(calls) == 1:
                        return httpx.Response(200, json={'choices': [{'message': {
                            'content': content, 'reasoning_content': 'private-internal-trace'}, 'finish_reason': 'length'}]})
                    return reply()
                result, router = await self.run_router(handler)
                self.assertEqual(result, ('OK', 'b'))
                self.assertEqual(router.remaining('a'), 0)
                self.assertNotIn('private-internal-trace', result[0])

    async def test_invalid_choice_type_fails_over(self):
        for choice in (None, 'invalid', 1):
            with self.subTest(choice=choice):
                calls = []
                def handler(request):
                    calls.append(request)
                    return httpx.Response(200, json={'choices': [choice]}) if len(calls) == 1 else reply()
                result, _ = await self.run_router(handler)
                self.assertEqual(result, ('OK', 'b'))

    def test_retry_after_http_date_and_invalid_values(self):
        future = format_datetime(datetime.now(timezone.utc) + timedelta(minutes=10), usegmt=True)
        self.assertGreater(_retry_after(httpx.Headers({'Retry-After': future})), 590)
        for value in ('nonsense', 'nan', 'inf', ''):
            self.assertEqual(_retry_after(httpx.Headers({'Retry-After': value})), 60)
        self.assertEqual(_retry_after(httpx.Headers({'Retry-After': '-1'})), 1)


class HistoryTests(unittest.TestCase):
    def test_context_keeps_system_and_latest_user_with_valid_order(self):
        messages = [{'role': 'system', 'content': 'SYS'}, {'role': 'user', 'content': 'old' * 10},
                    {'role': 'assistant', 'content': 'answer'}, {'role': 'user', 'content': 'new'}]
        self.assertEqual(bounded_messages(messages, 12), [messages[0], messages[-1]])
        self.assertEqual(len(messages), 4)
        with self.assertRaises(ContextTooLong):
            bounded_messages(messages, 5)

    def test_retention_is_per_chat_and_per_mode(self):
        st = Store(':memory:', max_messages=4)
        self.addCleanup(st.close)
        st.add(2, 'user', 'altra chat')
        st.set_pref(1, 'friends', 'on')
        st.set_model(1, 'a')
        for i in range(10):
            st.add_exchange(1, f'q{i}', f'a{i}')
            st.g_add(1, 'Luca', str(i))
        self.assertEqual([m['content'] for m in st.history(1, 100)], ['q8', 'a8', 'q9', 'a9'])
        self.assertEqual(st.g_history(1, 100), [('Luca', str(i)) for i in range(6, 10)])
        self.assertEqual(len(st.history(2, 100)), 1)
        st.clear(1)
        self.assertFalse(st.history(1, 100))
        self.assertFalse(st.g_history(1, 100))
        self.assertEqual(st.get_pref(1, 'friends'), 'on')
        self.assertEqual(st.get_model(1), 'a')
        self.assertEqual(len(st.history(2, 100)), 1)

    def test_existing_database_remains_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'chat.db')
            old = sqlite3.connect(path)
            old.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, role TEXT, content TEXT); INSERT INTO messages(chat_id,role,content) VALUES(1,"user","old");')
            old.close()
            st = Store(path, max_messages=2)
            try:
                self.assertEqual(st.history(1, 5)[0]['content'], 'old')
                st.add_exchange(1, 'new', 'answer')
                self.assertEqual([m['content'] for m in st.history(1, 5)], ['new', 'answer'])
            finally:
                st.close()

    def test_group_context_retains_current_question_when_history_is_trimmed(self):
        friend = Friend('Luca', '', 'a', '')
        s = settings(friends=[friend])
        initial = conversation_messages(friend, s, [], 'new')
        s.history_chars = sum(len(m['content']) for m in initial)
        result = conversation_messages(friend, s, [('Utente (Mario)', 'x' * 500), ('Luca', 'old answer')], 'new')
        self.assertEqual(result, initial)
        with self.assertRaises(ContextTooLong):
            conversation_messages(friend, settings(friends=[friend], history_chars=5), [], 'new')

    def test_emoji_messages_fit_and_preserve_content(self):
        text = '🙂' * 5000 + '\nabc\n' * 2000
        parts = list(chunks(text))
        self.assertEqual(''.join(parts), text)
        self.assertTrue(all(len(p.encode('utf-16-le')) // 2 <= 4000 for p in parts))

    def test_invalid_numeric_settings_are_rejected(self):
        for value in ('0', '-1', 'word'):
            with patch.dict(os.environ, {'HISTORY_MESSAGES': value}):
                with self.assertRaisesRegex(ValueError, 'HISTORY_MESSAGES'):
                    _positive_int('HISTORY_MESSAGES', 20)


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(':memory:')
        self.addCleanup(self.store.close)

    async def test_failed_request_is_not_saved(self):
        update, ctx = context(settings(), self.store, SimpleNamespace(complete=AsyncMock(side_effect=AllFailed(['offline']))))
        await on_text(update, ctx)
        self.assertFalse(self.store.history(1, 20))
        update.message.reply_text.assert_awaited()

    async def test_typing_failure_does_not_prevent_answer(self):
        update, ctx = context(settings(), self.store, SimpleNamespace(complete=AsyncMock(return_value=('answer', 'a'))))
        ctx.bot.send_chat_action.side_effect = TelegramError('typing unavailable')
        await on_text(update, ctx)
        self.assertEqual([m['content'] for m in self.store.history(1, 20)], ['ciao', 'answer'])
        update.message.reply_text.assert_awaited_once_with('answer')

    async def test_unauthorized_user_cannot_call_provider(self):
        router = SimpleNamespace(complete=AsyncMock())
        update, ctx = context(settings(allowed={2}), self.store, router)
        await on_text(update, ctx)
        router.complete.assert_not_awaited()
        self.assertFalse(self.store.history(1, 20))

    async def test_failed_friend_does_not_stop_next_friend(self):
        s = settings(friends=[Friend('Luca', '', 'a', ''), Friend('Giulia', '', 'b', '')])
        router = SimpleNamespace(complete=AsyncMock(side_effect=[AllFailed([]), ('Giulia: ciao', 'b')]))
        update, ctx = context(s, self.store, router)
        await friends_reply(update, ctx)
        self.assertEqual(self.store.g_history(1, 20), [('Utente (Mario)', 'ciao'), ('Giulia', 'ciao')])

    async def test_friend_messages_distinguish_ai_history_and_keep_user_request_last(self):
        s = settings(friends=[Friend('Luca', '', 'a', ''), Friend('Giulia', '', 'b', '')])
        self.store.g_add(1, 'Utente (Mario)', 'Ciao')
        self.store.g_add(1, 'Luca', 'Facciamo una gara di meme!')
        self.store.set_pref(1, 'rounds', '2')
        router = SimpleNamespace(complete=AsyncMock(return_value=('Posso aiutarti.', 'a')))
        update, ctx = context(s, self.store, router)
        update.message.text = 'Chi siete e quali modelli usate?'
        await friends_reply(update, ctx)
        self.assertEqual(router.complete.await_count, 4)
        for call in router.complete.await_args_list:
            messages = call.args[0]
            self.assertEqual(messages[-1], {'role': 'user', 'content': update.message.text})
            meme_message = next(m for m in messages if 'gara di meme' in m['content'])
            self.assertEqual(meme_message['role'], 'assistant')
            alias = call.args[1]
            self.assertIn(f"Il tuo modello effettivo e' {s.models[alias].id}", messages[0]['content'])
            self.assertIn(s.models[alias].provider, messages[0]['content'])
        second_messages = router.complete.await_args_list[1].args[0]
        self.assertIn({'role': 'assistant', 'content': 'Luca: Posso aiutarti.'}, second_messages)

    async def test_user_with_friend_name_stays_a_user(self):
        friend = Friend('Luca', '', 'a', '')
        s = settings(friends=[friend])
        router = SimpleNamespace(complete=AsyncMock(return_value=('Ciao.', 'a')))
        update, ctx = context(s, self.store, router)
        update.effective_user.full_name = 'Luca'
        await friends_reply(update, ctx)
        self.assertEqual(self.store.g_history(1, 20)[0], ('Utente (Luca)', 'ciao'))
        messages = conversation_messages(friend, s, self.store.g_history(1, 20), 'Aiutami')
        human = next(m for m in messages if m['content'] == 'Utente (Luca): ciao')
        self.assertEqual(human['role'], 'user')

    async def test_group_deadline_cancels_slow_friend(self):
        s = settings(friends=[Friend('Luca', '', 'a', '')], friends_timeout=0.02)
        async def slow(*args, **kwargs):
            await asyncio.Event().wait()
        update, ctx = context(s, self.store, SimpleNamespace(complete=slow))
        await asyncio.wait_for(friends_reply(update, ctx), 1)
        self.assertIn('Tempo massimo', update.message.reply_text.call_args.args[0])

    async def test_group_deadline_also_bounds_typing(self):
        s = settings(friends=[Friend('Luca', '', 'a', '')], friends_timeout=0.02)
        async def slow(*args, **kwargs):
            await asyncio.Event().wait()
        update, ctx = context(s, self.store, SimpleNamespace(complete=AsyncMock()))
        ctx.bot.send_chat_action.side_effect = slow
        await asyncio.wait_for(friends_reply(update, ctx), 1)
        ctx.application.bot_data['router'].complete.assert_not_awaited()
        self.assertIn('Tempo massimo', update.message.reply_text.call_args.args[0])

    async def test_invalid_friend_token_does_not_prevent_startup(self):
        s = settings(friends=[Friend('Luca', '', 'a', '', 'malformed')])
        app = build_application(s)
        self.assertEqual(app.concurrent_updates, 8)
        with self.assertLogs('bot', level='WARNING'), patch('bot.main.Bot', side_effect=InvalidToken('invalid')):
            await app.post_init(app)
        try:
            self.assertEqual(app.bot_data['friend_bots'], {})
            self.assertIsInstance(app.bot_data['st'], Store)
            self.assertIsInstance(app.bot_data['router'], Router)
        finally:
            await app.post_shutdown(app)
        self.assertTrue(app.bot_data['client'].is_closed)
        with self.assertRaises(sqlite3.ProgrammingError):
            app.bot_data['st'].history(1, 1)

    async def test_long_message_is_not_stored(self):
        s = settings(history_chars=2)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: self.fail('No HTTP'))) as client:
            update, ctx = context(s, self.store, Router(s, client))
            await on_text(update, ctx)
        self.assertFalse(self.store.history(1, 20))
        self.assertIn('troppo lungo', update.message.reply_text.call_args.args[0])

    async def test_cancelled_request_leaves_no_partial_history(self):
        router = SimpleNamespace(complete=AsyncMock(side_effect=asyncio.CancelledError))
        update, ctx = context(settings(), self.store, router)
        with self.assertRaises(asyncio.CancelledError):
            await on_text(update, ctx)
        self.assertFalse(self.store.history(1, 20))

    async def test_same_chat_is_serial_and_other_chats_can_progress(self):
        update, ctx = context(settings(), self.store, None)
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []
        @serialized
        async def handler(upd, context):
            calls.append(upd.effective_chat.id)
            if len(calls) == 1:
                started.set()
                await release.wait()
        first = asyncio.create_task(handler(update, ctx))
        await started.wait()
        second = asyncio.create_task(handler(update, ctx))
        other = SimpleNamespace(message=update.message, effective_user=update.effective_user,
                                effective_chat=SimpleNamespace(id=2))
        await asyncio.wait_for(handler(other, ctx), 1)
        self.assertEqual(calls, [1, 2])
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(calls, [1, 2, 1])
        self.assertFalse(ctx.application.bot_data['chat_locks'])

    async def test_edited_messages_are_ignored(self):
        callback = AsyncMock()
        update, ctx = context(settings(), self.store, None)
        update.message = None
        await serialized(callback)(update, ctx)
        callback.assert_not_awaited()


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.models_path = Path(self.tmp.name) / 'models.yaml'
        self.friends_path = Path(self.tmp.name) / 'friends.yaml'
        self.models_path.write_text('models:\n  a:\n    provider: groq\n    id: test\nchain: [a, a]\n')
        self.friends_path.write_text('friends: []\n')
        env = {'TELEGRAM_BOT_TOKEN': '123:dummy', 'GROQ_API_KEY': 'dummy',
               'ALLOWED_USER_IDS': '1, 2', 'MODELS_FILE': str(self.models_path),
               'FRIENDS_FILE': str(self.friends_path)}
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, env, clear=True).start()
        patch('bot.config.load_dotenv').start()

    def test_defaults_and_retention_minimum(self):
        os.environ['STORED_MESSAGES'] = '1'
        s = load()
        self.assertEqual(s.allowed, {1, 2})
        self.assertEqual(s.chain, ['a'])
        self.assertEqual(s.stored_messages, s.history + 2)
        self.assertEqual(s.request_timeout, 45)
        self.assertEqual(s.friends_mode, 'smart')
        self.assertEqual(s.friends_max_replies, 2)
        self.assertEqual(s.friends_max_requests, 8)

    def test_coordination_settings_and_roles_are_validated(self):
        os.environ['FRIENDS_MODE'] = 'unsupported'
        with self.assertRaisesRegex(ValueError, 'FRIENDS_MODE'):
            load()
        os.environ['FRIENDS_MODE'] = 'smart'
        os.environ['FRIENDS_MAX_REQUESTS'] = '0'
        with self.assertRaisesRegex(ValueError, 'FRIENDS_MAX_REQUESTS'):
            load()
        os.environ['FRIENDS_MAX_REQUESTS'] = '8'
        self.friends_path.write_text('friends: [{name: Luca, model: a, role: 123}]')
        with self.assertRaisesRegex(ValueError, 'friends.yaml'):
            load()
        self.friends_path.write_text('friends: [{name: Luca, model: a, role: Operativo}]')
        self.assertEqual(load().friends[0].role, 'Operativo')

    def test_invalid_catalogs_fail_with_clear_errors(self):
        for text in ('[]', 'models: []', 'models:\n  a: {provider: typo, id: test}',
                     'models:\n  a: {provider: groq, id: test}\nchain: [missing]'):
            with self.subTest(text=text):
                self.models_path.write_text(text)
                with self.assertRaises(ValueError):
                    load()

    def test_unknown_friend_and_duplicate_names_are_rejected(self):
        for text in ('friends: [{name: Luca, model: missing}]',
                     'friends: [{name: Luca, model: a}, {name: luca, model: a}]'):
            self.friends_path.write_text(text)
            with self.assertRaises(ValueError):
                load()

    def test_model_extra_body_is_loaded_and_reserved_fields_are_rejected(self):
        self.models_path.write_text('models:\n  a:\n    provider: groq\n    id: test\n    extra_body:\n      chat_template_kwargs:\n        enable_thinking: false\n')
        self.assertEqual(load().models['a'].extra_body, {'chat_template_kwargs': {'enable_thinking': False}})
        for extra in ('[]', '{messages: []}', '{model: other}', '{max_tokens: 100}'):
            self.models_path.write_text(f'models:\n  a: {{provider: groq, id: test, extra_body: {extra}}}\n')
            with self.assertRaisesRegex(ValueError, 'extra_body'):
                load()

    def test_bad_allowlist_reports_variable_name_without_value(self):
        os.environ['ALLOWED_USER_IDS'] = 'private-value'
        with self.assertRaisesRegex(ValueError, '^ALLOWED_USER_IDS') as exc:
            load()
        self.assertNotIn('private-value', str(exc.exception))


if __name__ == '__main__':
    unittest.main()
