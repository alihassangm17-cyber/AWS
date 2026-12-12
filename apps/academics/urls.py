from django.urls import path

from . import views

app_name = "academics"
urlpatterns = [
    path("chapter-options/", views.chapter_options, name="chapter_options"),
    path("topic-options/", views.topic_options, name="topic_options"),
]
