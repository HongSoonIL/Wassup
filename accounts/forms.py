from datetime import date
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone

from .models import User


AI_DATA_USE = (
    '대화와 개인 게시물은 계정에 저장돼요. 실제 AI 모델을 사용할 때는 답장이나 게시물 반응을 만들기 위해 '
    '관련 대화, 공유한 취향, 게시물 내용과 선택해서 올린 사진이 OpenAI에 전송될 수 있어요.'
)


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ('nickname', 'bio', 'birthday_month', 'birthday_day', 'birthday_shared')

    def clean(self):
        data = super().clean()
        month, day = data.get('birthday_month'), data.get('birthday_day')
        if month is None and day is None:
            data['birthday_shared'] = False
        else:
            try:
                date(2000, month, day)
            except (TypeError, ValueError):
                self.add_error('birthday_day', '달력에 있는 월과 일을 선택해 주세요.')
        return data

    def clean_bio(self):
        value = self.cleaned_data['bio']
        if len(value.splitlines()) > 1:
            raise forms.ValidationError('한 줄로 적어 주세요.')
        return value


class AgreementCheckbox(forms.CheckboxInput):
    def value_from_datadict(self, data, files, name):
        # CheckboxInput treats every nonempty string except "false" as checked.
        return str(data.get(name, '')).lower() in {'on', 'true', '1', 'yes'}


class SignupForm(UserCreationForm):
    data_use_notice = AI_DATA_USE

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if settings.INVITE_ONLY:
            self.fields['invite_code'] = forms.CharField(
                label='초대 코드', max_length=64,
                widget=forms.PasswordInput(render_value=True, attrs={'autocomplete': 'off'}),
            )

    def add_error(self, field, error):
        super().add_error(field, error)
        if field == 'invite_code':
            # A rejected code is masked, so a new one would be pasted after it: only an accepted entry is kept.
            self.fields[field].widget.render_value = False

    birth_date = forms.DateField(
        label='생년월일',
        input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
    )
    agree = forms.BooleanField(label='AI 친구 안내 및 대화 저장에 동의합니다.', widget=AgreementCheckbox)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'password1', 'password2', 'birth_date', 'agree')

    def clean_birth_date(self):
        born = self.cleaned_data['birth_date']
        today = timezone.localdate(timezone=ZoneInfo('Asia/Seoul'))
        birthday_is_upcoming = (today.month, today.day) < (born.month, born.day)
        if today.year - born.year - birthday_is_upcoming < 18:
            raise forms.ValidationError('만 18세 이상부터 가입할 수 있어요.')
        return born

    def save(self, commit=True):
        self.instance.birth_year = self.cleaned_data['birth_date'].year
        self.instance.agreed_at = timezone.now()
        return super().save(commit=commit)
