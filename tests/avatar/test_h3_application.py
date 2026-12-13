"""MiniMax H3 项目适配：全部在临时目录和模拟接口中验证，不联网。"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts' / 'avatar'))
import common as C
import run_avatar as R
import takes as TK


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def audio(path, seconds):
    import numpy as np
    sr = 16000
    x = np.zeros(int(sr * seconds), dtype=np.int16)
    words = []
    for i in range(int(seconds)):
        a, b = i + 0.1, min(i + 0.6, seconds)
        t = np.arange(int((b - a) * sr)) / sr
        x[int(a * sr):int(a * sr) + len(t)] = (np.sin(2 * np.pi * 200 * t) * 9000).astype(np.int16)
        words.append({'seg': 1, 'word': '测试', 'text': '测试。', 'start': a, 'end': b})
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as w:
        w.setparams((1, 2, sr, 0, 'NONE', 'not compressed'))
        w.writeframes(x.tobytes())
    return words


class H3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_eight_request_mappings(self):
        expected = {'16:9': '16:9 (Widescreen)', '9:16': '9:16 (Portrait Widescreen)',
                    '1:1': '1:1 (Square)', '2:3': '2:3 (Portrait Photo)', '3:2': '3:2 (Photo)',
                    '3:4': '3:4 (Portrait Standard)', '4:3': '4:3 (Standard)', '21:9': '21:9 (Ultrawide)'}
        for ratio, value in expected.items():
            body = C.build_request('uploaded-audio', 'uploaded-image', '动作文本', 100, 100,
                                   'default', ratio, application=C.DEFAULT_APP_ID)
            nodes = {(n['nodeId'], n['fieldName']): n['fieldValue'] for n in body['nodeInfoList']}
            self.assertEqual(nodes, {('34', 'audio'): 'uploaded-audio', ('36', 'image'): 'uploaded-image',
                                     ('91', 'text'): '动作文本', ('61', 'aspect_ratio'): value})
            self.assertEqual(body['instanceType'], 'default')
        with self.assertRaisesRegex(ValueError, '未开放随机种子'):
            C.build_request('a', 'i', 'p', 100, 100, 'default', '16:9', 42, C.DEFAULT_APP_ID)
        old = C.build_request('a', 'i', 'p', 1376, 768, 'plus', '16:9', 42, C.LEGACY_APP_ID)
        self.assertEqual(old['nodeInfoList'][-1]['nodeId'], '131')

    def test_image_ratio_override_and_auto(self):
        from PIL import Image
        src = self.base / 'portrait.png'
        Image.new('RGB', (600, 900), '#888888').save(src)
        for extra, want, source in [([], '2:3', 'image'), (['--ratio', '16:9'], '16:9', 'user')]:
            wd = self.base / source
            r = subprocess.run([sys.executable, str(ROOT / 'scripts/avatar/prepare_image.py'),
                                '--image', str(src), '--workdir', str(wd), *extra],
                               capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(r.returncode, 0, r.stderr)
            info = json.loads((wd / 'avatar/image_info.json').read_text(encoding='utf-8'))
            self.assertEqual(info['ratio_source'], source)
            if source == 'user':
                self.assertEqual(info['ratio'], want)
                self.assertGreater(info['cropped_fraction_lost'], 0)
            else:
                self.assertEqual(info['ratio'], '2:3')

    def test_15_second_boundary_and_longer_audio(self):
        for seconds in (9, 15, 15.01, 22.828, 30, 61):
            wd = self.base / str(seconds)
            wav = wd / 'out/merged.wav'
            words = audio(wav, seconds)
            dump(wd / 'out/words.json', {'words': words, 'audio_sha': R._util.file_sha(str(wav)), 'total_seconds': seconds})
            r = subprocess.run([sys.executable, str(ROOT / 'scripts/avatar/plan_segments.py'), '--workdir', str(wd)],
                               capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            plan = json.loads((wd / 'avatar/plan.json').read_text(encoding='utf-8'))
            self.assertTrue(all(s['duration'] <= 15.001 for s in plan['segments']))
            self.assertEqual(len(plan['segments']) == 1, seconds <= 15)
            self.assertAlmostEqual(sum(s['duration'] for s in plan['segments']), seconds, places=2)

    def test_new_app_rejects_overlong_plan_before_submission(self):
        wd = self.base
        wav = wd / 'out/merged.wav'
        audio(wav, 15.01)
        dump(wd / 'avatar/plan.json', {'total_seconds': 15.01, 'audio_sha': R._util.file_sha(str(wav)),
             'segments': [{'i': 1, 'duration': 15.01, 'audio': str(wav), 'audio_sha': R._util.file_sha(str(wav))}]})
        dump(wd / 'avatar/image_info.json', {'ratio': '16:9', 'width': 1376, 'height': 768})
        output = io.StringIO()
        with patch.object(sys, 'argv', ['run_avatar.py', '--workdir', str(wd), '--yes', '--voice-approved', '测试确认']), \
                patch.object(C, 'app_id', return_value=C.DEFAULT_APP_ID), \
                patch.object(C, 'http_json') as remote, patch.object(C, 'upload') as upload, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            with self.assertRaises(SystemExit) as raised:
                R.main()
            self.assertEqual(raised.exception.code, 1)
            remote.assert_not_called()
            upload.assert_not_called()
        self.assertIn('15 秒', output.getvalue())
        self.assertFalse((wd / 'voice_review.json').exists())
        self.assertFalse((wd / 'avatar/result.json').exists())

    def test_existing_key_fallback_and_cost_isolation(self):
        shared = self.base / 'shared-key'
        shared.write_text('test-only-key', encoding='utf-8-sig')
        with patch.dict(os.environ, {'RUNNINGHUB_API_KEY': '', 'RH_KEY_FILE': ''}), \
                patch.object(C, 'KEY_FILE', str(self.base / 'missing')), patch.object(C, 'SHARED_KEY_FILE', str(shared)):
            key, source = C.find_key()
            self.assertEqual(key, 'test-only-key')
            self.assertIn(str(shared), source)
        rp = self.base / 'projects/test/avatar/result.json'
        dump(rp.parent / 'plan.json', {'segments': []})
        old = {str(i): {'app_id': C.LEGACY_APP_ID, 'seconds': 10, 'usage': {'consumeCoins': 900}} for i in range(5)}
        dump(rp, {'results': old})
        with patch.object(C, 'WORKSPACE_ROOT', str(self.base)), patch.object(C, 'app_id', return_value=C.DEFAULT_APP_ID):
            self.assertIsNone(C.cost_estimate(9)[1])
            new = {str(i + 5): {'app_id': C.DEFAULT_APP_ID, 'seconds': 10, 'usage': {'consumeCoins': 10}} for i in range(5)}
            dump(rp, {'results': {**old, **new}})
            self.assertEqual(C.cost_estimate(9)[1], 9)

    def test_resume_preserves_original_app_and_prompt(self):
        state = R.State(str(self.base / 'result.json'))
        state.set('pending', 1, {'task': 'OLD', 'app_id': C.LEGACY_APP_ID, 'ratio': '9:16',
                                  'prompt': '原提示词', 'prompt_sha': 'original'})
        def http(url, body, key):
            self.assertTrue(url.endswith('/query'))
            return 200, {'status': 'SUCCESS', 'results': [{'outputType': 'mp4', 'url': 'https://example.invalid/a'}]}
        with patch.object(C, 'http_json', side_effect=http), patch.object(C, 'upload') as upload, \
                patch.object(R.urllib.request, 'urlretrieve', side_effect=lambda u, p: Path(p).write_bytes(b'video')):
            result = R.run_one({'i': 1, 'duration': 9}, '新提示词', None, 1376, 768, 'fake', 'default',
                               str(self.base), 1, 0, state, meta={'app_id': C.DEFAULT_APP_ID, 'ratio': '16:9'})
        upload.assert_not_called()
        self.assertEqual(result['app_id'], C.LEGACY_APP_ID)
        self.assertEqual(result['prompt'], '原提示词')
        self.assertEqual(result['ratio'], '9:16')
        self.assertFalse(state.d['pending'])

    def test_unknown_submission_cannot_repeat(self):
        state = R.State(str(self.base / 'result.json'))
        with patch.object(C, 'upload', return_value='audio'), patch.object(C, 'http_json', return_value=(0, {})) as http:
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, '提交结果未知'):
                    R.run_one({'i': 1, 'duration': 9, 'audio': 'audio.wav'}, 'p', 'img', 1376, 768, 'fake',
                              'default', str(self.base), 1, 1, state)
            self.assertEqual(http.call_count, 1)

    def test_new_submission_records_four_fields(self):
        state = R.State(str(self.base / 'result.json'))
        def http(url, body, key):
            if '/run/ai-app/' in url:
                self.assertTrue(url.endswith(C.DEFAULT_APP_ID))
                self.assertEqual({n['nodeId'] for n in body['nodeInfoList']}, {'34', '36', '91', '61'})
                return 200, {'taskId': 'NEW', 'status': 'RUNNING'}
            pending = state.get('pending', 1)
            self.assertEqual(pending['app_id'], C.DEFAULT_APP_ID)
            self.assertEqual(pending['ratio'], '16:9')
            self.assertEqual(pending['prompt'], '动作')
            return 200, {'status': 'SUCCESS', 'results': [{'outputType': 'mp4', 'url': 'https://example.invalid/a'}]}
        with patch.object(C, 'upload', return_value='audio'), patch.object(C, 'http_json', side_effect=http), \
                patch.object(R.urllib.request, 'urlretrieve', side_effect=lambda u, p: Path(p).write_bytes(b'video')):
            result = R.run_one({'i': 1, 'duration': 9, 'audio': 'audio.wav'}, '动作', 'img', 1376, 768, 'fake',
                               'default', str(self.base), 1, 0, state, meta={'app_id': C.DEFAULT_APP_ID, 'ratio': '16:9'})
        self.assertEqual(result['app_id'], C.DEFAULT_APP_ID)
        self.assertIsNone(result['seed'])

    def test_preview_gate_foreign_clips_and_seed_rejection(self):
        wd = self.base
        od = wd / 'avatar'
        wav = wd / 'out/merged.wav'
        audio(wav, 9)
        dump(od / 'plan.json', {'total_seconds': 9, 'audio_sha': R._util.file_sha(str(wav)),
             'segments': [{'i': 1, 'duration': 9, 'audio': str(wav), 'audio_sha': R._util.file_sha(str(wav))}]})
        dump(od / 'image_info.json', {'ratio': '16:9', 'width': 1376, 'height': 768})
        (od / 'prompts').mkdir()
        (od / 'prompts/segment_01.txt').write_text('动作', encoding='utf-8')
        def main(*args):
            buf = io.StringIO()
            with patch.object(sys, 'argv', ['run_avatar.py', '--workdir', str(wd), *args]), \
                    patch.object(C, 'app_id', return_value=C.DEFAULT_APP_ID), \
                    patch.object(C, 'load_config', return_value={}), patch.object(C, 'http_json') as remote, \
                    contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                try:
                    R.main()
                    code = 0
                except SystemExit as e:
                    code = e.code
                remote.assert_not_called()
            return code, buf.getvalue()
        code, out = main()
        self.assertEqual(code, 0)
        self.assertIn('费用待实测', out)
        self.assertFalse((od / 'result.json').exists())
        self.assertEqual(main('--yes')[0], 5)
        self.assertFalse((od / 'result.json').exists())
        self.assertEqual(main('--seed', '42', '--yes')[0], 2)
        self.assertFalse((wd / 'voice_review.json').exists())
        clip = od / 'clip.mp4'
        clip.write_bytes(b'old')
        dump(od / 'result.json', {'results': {'1': {'file': str(clip), 'app_id': C.LEGACY_APP_ID}}})
        before = (od / 'result.json').read_bytes()
        code, out = main()
        self.assertEqual(code, 1)
        self.assertIn('不能自动复用', out)
        self.assertEqual((od / 'result.json').read_bytes(), before)
        dump(od / 'result.json', {'results': {'1': {'file': str(clip), 'app_id': C.DEFAULT_APP_ID, 'ratio': '9:16'}}})
        self.assertEqual(main()[0], 1)

    def test_cli_restores_foreign_pending_without_generating_new_segments(self):
        od = self.base / 'avatar'
        (od / 'clips').mkdir(parents=True)
        (od / 'prompts').mkdir()
        segs = [{'i': i, 'duration': 9, 'audio': 'unused.wav'} for i in (1, 2, 3)]
        dump(od / 'plan.json', {'segments': segs})
        dump(od / 'image_info.json', {'ratio': '16:9', 'width': 1376, 'height': 768})
        for i in (1, 2, 3):
            (od / ('prompts/segment_%02d.txt' % i)).write_text('新提示词', encoding='utf-8')
        oldclip = od / 'clips/seg_01.mp4'
        oldclip.write_bytes(b'old')
        dump(od / 'result.json', {'results': {'1': {'file': str(oldclip), 'app_id': C.LEGACY_APP_ID}},
             'pending': {'2': {'task': 'OLD', 'app_id': C.LEGACY_APP_ID, 'ratio': '16:9', 'prompt': '原提示词'}}})
        def query(url, body, key):
            self.assertTrue(url.endswith('/query'))
            self.assertEqual(body['taskId'], 'OLD')
            return 200, {'status': 'SUCCESS', 'results': [{'outputType': 'mp4', 'url': 'https://example.invalid/a'}],
                         'usage': {'consumeMoney': 0, 'consumeCoins': 12, 'thirdPartyConsumeMoney': 0.05}}
        output = io.StringIO()
        with patch.object(sys, 'argv', ['run_avatar.py', '--workdir', str(self.base), '--yes']), \
                patch.object(C, 'verify_plan_audio', return_value=True), patch.object(C, 'require_key', return_value='fake'), \
                patch.object(C, 'app_id', return_value=C.DEFAULT_APP_ID), patch.object(C, 'load_config', return_value={}), \
                patch.object(C, 'upload') as upload, patch.object(C, 'http_json', side_effect=query), \
                patch.object(R.urllib.request, 'urlretrieve', side_effect=lambda u, p: Path(p).write_bytes(b'video')), \
                contextlib.redirect_stdout(output):
            R.main()
            upload.assert_not_called()
        result = json.loads((od / 'result.json').read_text(encoding='utf-8'))
        self.assertEqual(set(result['results']), {'1', '2'})
        self.assertEqual(result['results']['2']['app_id'], C.LEGACY_APP_ID)
        self.assertFalse((self.base / 'voice_review.json').exists())
        self.assertIn('12.0 RH 币', output.getvalue())
        self.assertIn('0.05 元三方服务费', output.getvalue())

    def test_take_restore_preserves_app_and_ratio(self):
        od = self.base / 'avatar'
        (od / 'clips').mkdir(parents=True)
        clip = od / 'clips/seg_01.mp4'
        clip.write_bytes(b'old-video')
        meta = {'i': 1, 'file': str(clip), 'app_id': C.LEGACY_APP_ID, 'ratio': '9:16', 'seed': 42}
        dump(od / 'result.json', {'results': {'1': meta}, 'pending': {}, 'seeds': {}})
        TK.archive(str(od), 1, meta)
        clip.write_bytes(b'new-video')
        dump(od / 'result.json', {'results': {'1': {**meta, 'app_id': C.DEFAULT_APP_ID, 'ratio': '16:9', 'seed': None}},
                                'pending': {}, 'seeds': {}})
        TK.use(str(od), 1, 1)
        restored = json.loads((od / 'result.json').read_text(encoding='utf-8'))['results']['1']
        self.assertEqual(restored['app_id'], C.LEGACY_APP_ID)
        self.assertEqual(restored['ratio'], '9:16')
        self.assertEqual(clip.read_bytes(), b'old-video')


if __name__ == '__main__':
    unittest.main()
