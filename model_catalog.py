"""Pinned PhoneticXeus and multilingual Whisper inference files.

Each tuple is (byte count, SHA-256). Only the four inference files are needed.
The tokenizer and multilingual vocabulary are identical across these revisions.
"""

import os
from pathlib import Path

from settings import WHISPER_MODEL

# Code and configuration for XEUS_REVISION. Pin every Python file executed by
# the local model loader as well as the separately downloaded weights.
XEUS_SHA256 = 'ad58bf20a60e9d0380327bd8b2d0e8e90a9b8de2adccbfb479f9b21ea85eda18'
XEUS_FILES = {
    'README.md': '776ab41615020b3ae621d231353b70f40b2533849542d735109386ad2c97c284',
    'config.json': 'e3a1159d19f0908ecf21053c854e5f1994e90e6339a01025ea081d965d7d5a1b',
    'configuration_phoneticxeus.py': 'be6167a7f8572cfe37407ac3b92379c46664dcf24f7e7d74ee6013d3c2c3dd51',
    'ipa_vocab.json': '96c70e0f72c02aa882a6cf9083b2e1a007c37ff5890a94afc3bf0039748654c3',
    'modeling_phoneticxeus.py': '7583603ff37667ce3d0d84760280e8d9d5cbeb20de749f41db2c9fd3feea256a',
    'pxeus/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/core/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/core/utils.py': 'e837c100eaa0b3b6df572b0e0743550767a32139010e74de1a1d288a274cc665',
    'pxeus/espnet_import/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/espnet_import/attention.py': '281729d0e2e7450e1b3c702d09afde9b5d948837ce8eed867f583c804d689c23',
    'pxeus/espnet_import/cgmlp.py': '027fd6754daab5a2b4080a3affc1edeb8b63a0997720bd6e98efc37bb3358ef3',
    'pxeus/espnet_import/embedding.py': '2ec7912011a0fb75250ca2cf3d5d4e9708542cdaa559cff50fc063dc6410d1eb',
    'pxeus/espnet_import/fastformer.py': 'e1a3a07a4b35dd187e2054a60936bbc9f6e88b8ac01bcf19a096ab962a65528f',
    'pxeus/espnet_import/label_smoothing_loss.py': 'b1ae7794efe3f2650dc5c50cffa5f568a65398b162988fa59c39d6b7aa390977',
    'pxeus/espnet_import/layer_norm.py': '09ae1baa48bd76813f53b0deeadbc8ede816258acdc64ec7e4edbf81cff39ab2',
    'pxeus/espnet_import/nets_utils.py': 'a36c74c940d910d75f633e0c163dc258c05b4329b6a2c732c3d791026366e502',
    'pxeus/espnet_import/positionwise_feed_forward.py': 'b9980b46e2c2bec968c20bfa99a494996e156d53db95dbbb7005c0a2fc76eef0',
    'pxeus/espnet_import/repeat.py': '9fefa31e135c0f8c4da1ac9437be162075210bf5f23fcd1b702d256e584783ad',
    'pxeus/espnet_import/subsampling.py': 'f0b25ecf19b516b4d0626273a7b78042676176b3d37df75ba54ed909d03cd5d7',
    'pxeus/model/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/model/powsm/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/model/powsm/ctc.py': '88d945d8f71db7cc5da335707747fe707d79f9e2d65b74f6ffd219938de621aa',
    'pxeus/model/powsm/e_branchformer.py': '5870009388038a29368358095350da6f4ca7e8a8a8a7f78e38de1294dbc6aa93',
    'pxeus/model/powsm/specaug.py': 'c3266cfdc40c25c908c6e3d0357506a097f668a15266fde7103b19fe37b29e25',
    'pxeus/model/powsm/utils.py': 'd075f02ad6bd492d494f2afbbac0d06807d6d0c1a351a4c696a200d9abb8a631',
    'pxeus/model/xeusphoneme/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/model/xeusphoneme/builders.py': '2287ea7e83d944358a136b83c558017a663d610a4904017345fa47873743241c',
    'pxeus/model/xeusphoneme/cnn_frontend.py': 'c8a303f39b471e1ec33fa9e549c073220a014da5f3a373a47ec2e57a9ff50683',
    'pxeus/model/xeusphoneme/linear_layer.py': '4d4e40cda034d1674fbb395e2703c4b3ddd5aac93e2b32f4956c6e580168253b',
    'pxeus/model/xeusphoneme/resources/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/model/xeusphoneme/resources/ipa_vocab.json': '96c70e0f72c02aa882a6cf9083b2e1a007c37ff5890a94afc3bf0039748654c3',
    'pxeus/model/xeusphoneme/resources/xeus_config.yaml': '382ab33c232e14ccf3eabdd0129db239ae0420fc2d8546098a4260820255062e',
    'pxeus/model/xeusphoneme/xeuspr_inference.py': '742d51fcf39ea12d39817aab01f0bd30026b77f57eb88d21f43510226bfb91d9',
    'pxeus/model/xeusphoneme/xeuspr_model.py': 'f9aa59fa7c9ae0761a49253b972f5140abdb9b5033c62d751a2b2f9240e0e011',
    'pxeus/recipe/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/recipe/phone_recognition/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'pxeus/recipe/phone_recognition/greedy_ctc_strategy.py': 'e7aa4c2849b9c02e6f3fda399970a37a6ff0a2e4906171b6a0d52015d9f67c6c',
    'pxeus/utils/__init__.py': '4698425f6b0c88a00e4058e055b0fba2d393021d55f38a98a2c0827d12253cc9',
    'pxeus/utils/pylogger.py': '680eaba59200727b1489bf53a52e61fa1ff18d812a3e6ea960ad93cbf6a57158',
}

SHARED = {
    'tokenizer.json': (2203239, 'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab'),
    'vocabulary.txt': (459861, '34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913'),
}
SNAPSHOTS = {
    'small': {
        'revision': '536b0662742c02347bc0e980a01041f333bce120',
        'files': {
            **SHARED,
            'config.json': (2370, 'b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828'),
            'model.bin': (483546902, '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671'),
        },
    },
    'base': {
        'revision': 'ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66',
        'files': {
            **SHARED,
            'config.json': (2309, '56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a'),
            'model.bin': (145217532, 'd01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9'),
        },
    },
    'tiny': {
        'revision': 'd90ca5fe260221311c53c58e660288d3deb8d356',
        'files': {
            **SHARED,
            'config.json': (2249, 'a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8'),
            'model.bin': (75538270, 'dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1'),
        },
    },
}


def whisper_engine(model=WHISPER_MODEL):
    """Native installations keep their existing PyTorch runtime."""
    engine = os.environ.get('WHISPER_ENGINE', 'original').strip().lower()
    if engine == 'auto':
        return 'faster-whisper' if model in SNAPSHOTS else 'original'
    if engine == 'faster-whisper' and model not in SNAPSHOTS:
        raise ValueError(
            'WHISPER_ENGINE=faster-whisper admet tiny, base o small. Tria auto per als altres models.'
        )
    if engine not in {'original', 'faster-whisper'}:
        raise ValueError('WHISPER_ENGINE ha de ser auto, original o faster-whisper.')
    return engine


def fast_path(models, model=WHISPER_MODEL):
    return Path(models) / 'faster-whisper' / model


def local_whisper_ready(models, model=WHISPER_MODEL):
    if whisper_engine(model) == 'original':
        path = models / 'whisper' / (model + '.pt')
        return path.is_file() and path.stat().st_size > 0
    root = fast_path(models, model)
    return all(
        (root / name).is_file() and (root / name).stat().st_size == size
        for name, (size, _) in SNAPSHOTS[model]['files'].items()
    )
