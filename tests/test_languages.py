from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from forge.assistant import Assistant, app_query
from forge.config import Config, load_config, validate_config_values
from forge.desktop import Application, TextBox, open_visible
from forge.errors import ConfigError
from forge.i18n import CATALOGUES, tr
from forge.languages import LANGUAGES, conversation_code, recognition_code, spoken_command
from forge.settings import settings_fields
from forge.voice.local import LocalVoice
from forge.voice.models import VoiceModels
from forge.voice.state import VoiceState, VoiceUpdate


@pytest.mark.parametrize('phrase,expected', [
    ('फायरफक्स खोल्नुहोस्।', 'Firefox'), ('Firefox खोल्देऊ', 'Firefox'),
    ('फायर फक्स खोल', 'Firefox'), ('Firefoxलाई खोल', 'Firefox'), ('ब्राउजर खोल न', 'Browser'),
    ('File Manager खोल्नुहोस', 'File Manager'),
    ('टी लन्चर खोल्नुहोस्', 'TLauncher'), ('TLauncher open gara', 'TLauncher'),
    ('फाइल म्यानेजर खोल', 'File Manager'), ('फ़ायरफ़ॉक्स खोलिए', 'Firefox'),
    ('打开火狐。', 'Firefox'), ('abre Firefox', 'Firefox'),
    ('ouvre Firefox', 'Firefox'), ('apri Firefox', 'Firefox'),
])
def test_local_app_intents(phrase, expected):
    assert app_query(phrase) == expected


@pytest.mark.parametrize('phrase', ['फायरफक्स खोल अनि डाउनलोड गर', '打开火狐然后下载', 'abre Firefox y después descarga', 'Open Firefox and download a file'])
def test_compound_commands_not_dispatched_as_apps(phrase):
    assert app_query(phrase) is None


def test_supported_language_choices_and_preferred_recognition(tmp_path: Path):
    assert set(LANGUAGES) == {'ne', 'en', 'hi', 'zh', 'es', 'fr', 'it'}
    default = load_config(base_dir=tmp_path, environ={})
    assert default.conversation_language == 'en' and recognition_code(default) == 'en'
    native = validate_config_values({'conversation_language':'ne','interface_language':'ne'}, base_dir=tmp_path)
    assert recognition_code(native) == 'ne'
    assert conversation_code('auto','मलाई सहयोग गर्नुहोस्') == 'ne'
    assert conversation_code('auto','मुझे बताइए') == 'hi'
    assert conversation_code('auto','打开计算器') == 'zh'
    assert conversation_code('auto','abre Firefox') == 'es'
    assert conversation_code('auto','ouvre Firefox') == 'fr'
    assert conversation_code('auto','apri Firefox') == 'it'
    with pytest.raises(ConfigError): validate_config_values({'conversation_language':'de'}, base_dir=tmp_path)
    fields = {field['key']:field for field in settings_fields(native)}
    assert fields['interface_language']['choices'][0] == 'ne'
    assert fields['voice_stt_language']['choices'][:2] == ['preferred','auto']


def test_localized_desktop_result_preserves_application_identity():
    app = Application('Firefox Web Browser','firefox.desktop',True)
    class Backend:
        def search(self, query):
            assert query == 'Firefox'
            return [TextBox('Firefox Web Browser',.99,(1,2))]
        def choose(self, candidate, application):
            assert application == app
            return True
        def dismiss(self): raise AssertionError('unexpected dismissal')
    result = open_visible('फायरफक्स', Config(conversation_language='ne'), backend=Backend(), apps=[app], language='ne')
    assert 'Firefox Web Browser' in result and 'खोलियो' in result


def test_native_corrections_are_distinct_from_actual_intents():
    a = Assistant.__new__(Assistant); a.language='ne';a.service=SimpleNamespace(config=Config(conversation_language='ne'))
    a._apps=[Application('Firefox Web Browser','firefox.desktop',True),Application('Calculator','calculator.desktop'),Application('TLauncher','tlauncher.desktop'),Application('Files','nemo.desktop',aliases=('File Manager',))]
    assert app_query('खोल्नुहोस्, Firefox खोल्ड,') is None
    assert a.suggest_spoken_app('खोल्नुहोस्, Firefox खोल्ड,') == 'फायरफक्स खोल्नुहोस्'
    assert a.suggest_spoken_app('क्यालकुल,') == 'क्यालकुलेटर खोल्नुहोस्'
    assert a.suggest_spoken_app('फायरफक्स खोल अनि डाउनलोड गर') is None
    assert 'फाइल म्यानेजर' in a.vocabulary


@pytest.mark.parametrize('preference,expected,alternative', [
    ('ne', 'आवेदन फारको उसको', 'खोल्नुहोस्, Firefox खोल्ड,'),
    ('auto', 'खोल्नुहोस्, Firefox खोल्ड,', 'आवेदन फारको उसको'),
])
def test_nepali_recheck_keeps_both_transcriptions(tmp_path, monkeypatch, preference, expected, alternative):
    voice = LocalVoice(Config(data_dir=tmp_path, conversation_language=preference), lambda _: None)
    ratna = SimpleNamespace(speech_detected=True, transcribe=lambda _: 'आवेदन फारको उसको')
    segment = SimpleNamespace(text='खोल्नुहोस्, Firefox खोल्ड,', avg_logprob=-.4, compression_ratio=1.2, no_speech_prob=.1)
    whisper = SimpleNamespace(transcribe=lambda *args, **kwargs: ([segment], SimpleNamespace(language='ne', duration_after_vad=1.5)))
    monkeypatch.setattr(voice, '_ratna_enabled', lambda: True)
    monkeypatch.setattr(voice, '_nepali_stt', lambda: ratna)
    monkeypatch.setattr(voice, '_stt', lambda: whisper)
    assert voice.transcribe(np.ones(24000, dtype=np.float32) * .1) == expected
    assert voice.last_recognition['alternatives'] == [alternative]
    assert list(tmp_path.iterdir()) == []


def test_voice_language_models_and_overlay_messages(tmp_path: Path):
    config = Config(data_dir=tmp_path, conversation_language='ne')
    models = VoiceModels.from_config(config)
    assert models.piper.name == 'ne_NP-google-medium.onnx'
    assert models.piper_for('en').name == 'en_US-lessac-medium.onnx'
    assert models.ratna.name == 'ratna-ne'
    update=VoiceUpdate(VoiceState.LISTENING,'बोल्नुहोस्',.4,'ne')
    assert VoiceUpdate.from_json(update.to_dict()) == update
    assert tr('ne','Opened {app} through the desktop launcher.',app='Firefox').endswith('Firefox खोलियो।')
    for language in LANGUAGES:
        assert app_query(spoken_command(language,'Firefox')) == 'Firefox'
        assert tr(language,'Allow') and tr(language,'Deny')


@pytest.mark.parametrize('language,voice,locale', [('en','af_heart','en-us'),('hi','hf_alpha','hi'),('zh','zf_xiaobei','cmn'),('es','ef_dora','es'),('fr','ff_siwis','fr-fr'),('it','if_sara','it')])
def test_language_matched_kokoro_voice(tmp_path,monkeypatch,language,voice,locale):
    local=LocalVoice(Config(data_dir=tmp_path,conversation_language=language),lambda _:None)
    calls=[]
    class Model:
        def create(self,text,**kwargs): calls.append(kwargs);return np.ones(2400,dtype=np.float32)*.1,24000
    monkeypatch.setattr(local,'_tts',lambda:Model())
    local.synthesize(LANGUAGES[language].sample)
    assert calls[0]['voice']==voice and calls[0]['lang']==locale
