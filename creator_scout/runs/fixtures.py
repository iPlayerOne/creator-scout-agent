"""Deterministic synthetic profiles for an offline end-to-end run."""

from ..core.domain import Profile
from ..infrastructure.instagram import canonical_instagram_url


def demo_profiles() -> list[Profile]:
    """Synthetic fixture for local testing; never presented as live data."""
    return [
        Profile("demo_style_masha", canonical_instagram_url("demo_style_masha"), "Masha", "Образы, примерки, покупки WB и Ozon. Спокойный стиль.", 12500, posts_count=210, latest_posts=[{"caption": "Примерка базовых платьев и жакетов", "likesCount": 640, "commentsCount": 37}, {"caption": "Осенние образы: 5 сочетаний", "likesCount": 510, "commentsCount": 22}], related_handles=["demo_lera_fits", "demo_kate_daily"]),
        Profile("demo_anna_looks", canonical_instagram_url("demo_anna_looks"), "Anna", "Капсульный гардероб, обзоры одежды, ежедневные образы.", 28900, posts_count=340, latest_posts=[{"caption": "Собираю капсулу на неделю", "likesCount": 1230, "commentsCount": 56}, {"caption": "Честный обзор заказа", "likesCount": 820, "commentsCount": 48}], related_handles=["demo_lera_fits", "demo_mila_tryon"]),
        Profile("demo_lera_fits", canonical_instagram_url("demo_lera_fits"), "Lera", "Минималистичные образы, примерки, обзоры маркетплейсов.", 15700, posts_count=198, latest_posts=[{"caption": "3 образа с одной юбкой", "likesCount": 760, "commentsCount": 41}, {"caption": "Распаковка: что оставила", "likesCount": 690, "commentsCount": 36}]),
        Profile("demo_kate_daily", canonical_instagram_url("demo_kate_daily"), "Kate", "Повседневная мода, комфортные силуэты, стиль без сложностей.", 18300, posts_count=260, latest_posts=[{"caption": "Удобный образ на каждый день", "likesCount": 880, "commentsCount": 44}]),
        Profile("demo_mila_tryon", canonical_instagram_url("demo_mila_tryon"), "Mila", "Примерки, подборки одежды и честные отзывы.", 9900, posts_count=145, latest_posts=[{"caption": "Примеряю новинки недели", "likesCount": 530, "commentsCount": 29}]),
        Profile(
            "demo_official_store",
            canonical_instagram_url("demo_official_store"),
            "Demo Store",
            "Официальный магазин женской одежды. Заказ по ссылке.",
            52000,
            posts_count=880,
            latest_posts=[{"caption": "Новая коллекция в нашем интернет-магазине"}],
        ),
        Profile(
            "demo_food_diary",
            canonical_instagram_url("demo_food_diary"),
            "Food Diary",
            "Рецепты, кофейни и обзоры ресторанов.",
            21400,
            posts_count=410,
            latest_posts=[{"caption": "Готовим завтрак за 15 минут"}],
        ),
        Profile(
            "demo_travel_notes",
            canonical_instagram_url("demo_travel_notes"),
            "Travel Notes",
            "Маршруты, отели и личные заметки из поездок.",
            8700,
            posts_count=120,
            latest_posts=[{"caption": "Три дня у моря: маршрут и бюджет"}],
        ),
    ]
