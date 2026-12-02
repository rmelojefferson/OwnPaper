from django.core.serializers.json import Deserializer, Serializer as JSONSerializer

from .arquivo_migracao import EncoderSemPerda


class Serializer(JSONSerializer):
    def _init_options(self):
        super()._init_options()
        self.json_kwargs["cls"] = EncoderSemPerda
