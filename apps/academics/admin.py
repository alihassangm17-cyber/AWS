from django.contrib import admin

from .models import Chapter, Curriculum, CurriculumSubject, EducationBoard, GradeLevel, LearningOutcome, Subject, Topic


class TopicInline(admin.TabularInline):
    model = Topic
    extra = 1


@admin.register(Chapter)
class ChapterAdmin(admin.ModelAdmin):
    list_display = ("number", "title", "curriculum_subject")
    list_filter = ("curriculum_subject__grade__curriculum", "curriculum_subject__subject")
    inlines = [TopicInline]


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_enabled")


admin.site.register(EducationBoard)
admin.site.register(Curriculum)
admin.site.register(GradeLevel)
admin.site.register(CurriculumSubject)
admin.site.register(Topic)
admin.site.register(LearningOutcome)
