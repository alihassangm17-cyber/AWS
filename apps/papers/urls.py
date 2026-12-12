from django.urls import path

from . import views

app_name = "papers"
urlpatterns = [
    path("", views.paper_list, name="list"),
    path("<uuid:pk>/", views.editor, name="editor"),
    path("<uuid:pk>/action/", views.action, name="action"),
    path("<uuid:pk>/reorder/", views.reorder, name="reorder"),
    path("<uuid:pk>/q/new/", views.question_modal, name="custom_modal"),
    path("<uuid:pk>/q/<uuid:uid>/edit/", views.question_modal, name="edit_modal"),
    path("<uuid:pk>/pick/", views.picker_modal, name="picker"),
    path("<uuid:pk>/finalize/", views.finalize_view, name="finalize"),
    path("<uuid:pk>/revise/", views.revise, name="revise"),
    path("<uuid:pk>/delete/", views.delete_view, name="delete"),
]
