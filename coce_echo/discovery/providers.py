"""Discovery adapters describe actual capabilities; none claim automated research."""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode


def search_links(query: str) -> dict[str, str]:
    """Build public search URLs without making a network request."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Введите поисковый запрос.")
    query = query.strip()
    return {
        "Яндекс": "https://yandex.ru/search/?" + urlencode({"text": query}),
        "Google": "https://www.google.com/search?" + urlencode({"q": query}),
    }


class DiscoveryProvider(Protocol):
    id: str
    label: str
    capabilities: tuple[str, ...]
    description: str


@dataclass(frozen=True)
class LocalProvider:
    id: str
    label: str
    capabilities: tuple[str, ...]
    description: str


_PROVIDERS: dict[str, DiscoveryProvider] = {
    item.id: item for item in (
        LocalProvider("manual", "Ручной ввод", ("manual_entry",),
                      "Пользователь добавляет проверенные сведения самостоятельно."),
        LocalProvider("import", "Импорт JSON / CSV", ("preview", "import", "export"),
                      "Загрузка локального файла с проверкой и предпросмотром."),
        LocalProvider("search-links", "Поисковые ссылки", ("search_links",),
                      "Открывает запрос в Яндексе или Google; результаты не собираются автоматически."),
        LocalProvider("chatgpt", "ChatGPT Research", ("research_prompt", "import"),
                      "Готовит текст задания для внешнего ChatGPT. Встроенного ИИ и автоматического обращения к API нет."),
    )
}


def get_providers() -> tuple[DiscoveryProvider, ...]:
    return tuple(_PROVIDERS.values())


def register_provider(provider: DiscoveryProvider) -> None:
    """Extension point for future explicit adapters, without replacing built-ins."""
    if not provider.id or provider.id in _PROVIDERS:
        raise ValueError("Провайдер с таким идентификатором уже зарегистрирован.")
    _PROVIDERS[provider.id] = provider
