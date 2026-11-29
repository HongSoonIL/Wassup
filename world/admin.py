from django import forms
from django.contrib import admin

from .models import Character, Persona, ProfilePhoto, RoutineTemplate, SchoolEvent


class PersonaInline(admin.StackedInline):
    model = Persona
    can_delete = False


class RoutineTemplateInline(admin.TabularInline):
    model = RoutineTemplate
    extra = 1


class ProfilePhotoInlineForm(forms.ModelForm):
    class Meta:
        model = ProfilePhoto
        fields = ('image', 'set_at', 'ai_generated')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['image'].required = not self.instance.bundled_portrait
        self.fields['image'].disabled = bool(self.instance.bundled_portrait)


class ProfilePhotoInline(admin.TabularInline):
    """현재 프사를 바꾸면 자동으로 한 줄이 생긴다. 지난 프사를 직접 넣을 때는 시각을 과거로 적는다."""

    model = ProfilePhoto
    form = ProfilePhotoInlineForm
    extra = 0
    fields = ('image', 'bundled_portrait', 'set_at', 'ai_generated')
    readonly_fields = ('bundled_portrait',)


@admin.register(Character)
class CharacterAdmin(admin.ModelAdmin):
    list_display = ('name', 'age', 'major', 'status_message')
    search_fields = ('name',)
    inlines = [PersonaInline, RoutineTemplateInline, ProfilePhotoInline]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'profile_image':
            kwargs['help_text'] = '새 사진을 저장하면 친구 프로필에 공개되고 이전 사진은 프로필 사진 기록에 남아요.'
        elif db_field.name == 'background_image':
            kwargs['help_text'] = '프로필 상단에 가로로 표시해요. 비우면 기본 배경이 보여요.'
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(Persona)
class PersonaAdmin(admin.ModelAdmin):
    list_display = ('character',)
    list_select_related = ('character',)


@admin.register(RoutineTemplate)
class RoutineTemplateAdmin(admin.ModelAdmin):
    list_display = ('character', 'weekday', 'start_time', 'end_time', 'activity', 'state')
    list_filter = ('character', 'weekday', 'state')



@admin.register(SchoolEvent)
class SchoolEventAdmin(admin.ModelAdmin):
    list_display = ('label', 'kind', 'start_date', 'end_date_exclusive', 'revision')
