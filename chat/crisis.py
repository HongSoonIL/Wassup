"""Immediate Korean support for explicit disclosures in the team beta chat."""
import re
import unicodedata
from datetime import timedelta

FOLLOWUP_WINDOW = timedelta(minutes=30)

# Every notice can repeat for 30 minutes, so each one name the replies that end them (see SAFE and CLOSE_WORDS).
EXIT_HINT = "지금은 안전하다면 '이제 안전해', 다른 이야기를 하고 싶다면 '다른 얘기 하자'라고 보내 주세요."
CHECK_IN = (
    '말해 주셔서 고마워요. 지금 당장 스스로를 다치게 할 것 같나요? '
    '믿을 만한 사람에게 지금 곁에 와 달라고 해 주세요. 이미 다쳤거나 당장 위험하면 '
    '한국에서는 119에, 다른 나라에서는 현지 응급번호에 바로 전화해 주세요. 한국에서는 자살예방상담전화 109로도 상담받을 수 있어요. '
    + EXIT_HINT
)
URGENT = (
    '지금은 바로 사람의 도움이 필요해요. 한국이면 119에, 다른 나라면 현지 응급번호에 지금 전화해 주세요. '
    '직접 전화하기 어렵다면 곁에 있는 사람에게 대신 전화해 달라고 해 주세요. '
    '가능하면 위험한 물건에서 떨어져서 사람이 있는 곳에 있어 주세요. '
    + EXIT_HINT
)
STAY_CONNECTED = (
    '지금 곁에 있어 줄 사람에게 연락할 수 있을까요? '
    '“지금 혼자 있기 힘들어. 잠깐 와 줄래?”라고 보내도 괜찮아요. '
    '이미 다쳤거나 스스로를 해칠 것 같으면 바로 현지 응급번호로 전화해 주세요. 한국에서는 119예요. '
    + EXIT_HINT
)
HELP_COMING = '도움을 요청하셨군요. 가능하면 곁에 있는 사람과 함께 있어 주세요. 구급대나 의료진과 연결됐다면 그분들의 안내를 따라 주세요.'
CLOSE = '말해 주셔서 고마워요. 다시 위험해지면 곁에 있는 사람이나 응급 서비스에 바로 도움을 요청해 주세요.'
CONNECT_NOW = '지금 그 사람에게 연락해 주세요. 혼자 있기 어렵다면 함께 있어 달라고 말해도 괜찮아요.'

# Match affirmative predicates, not topic nouns or ordinary intensifiers such as "피곤해 죽겠다".
# Remove only the negated predicate so a second, current disclosure still takes precedence.
NEGATED = re.compile(
    r'(?:죽고싶|자해하고싶|자살하고싶)(?:지(?:는|도)?않|진않|은(?:건|게|생각은)아니|은(?:생각|마음)(?:은|이)?없)'
    r'|(?:자해|자살)(?:할(?:생각|마음|의도|계획)(?:은|이)?없|하지(?:는)?않|안할)'
)
ACUTE = re.compile(
    r'(?:자해|자살)(?:를|을)?(?:했어|했음|했다|해버렸|시도했|할거야|할거예요|할래|할것같|할생각이야|하려고)'
    r'|(?:목숨을끊|죽)(?:을거야|을거예요|을생각이야|으려고)'
    r'|(?:나자신|내몸|스스로|나스스로)(?:을|를)?(?:해칠|다치게할)(?:것같|거야)'
    r'|(?:약|수면제)(?:을|를)?(?:한꺼번에|한통|잔뜩|너무많이|과다)(?:를|을)?(?:먹었|삼켰|복용했)'
    r'|^(?:내가|나는|나진짜|나이제|나|오늘)?죽을래(?:요)?$'
    r'|(?:손목을?)(?:그었|그을거|긋고싶)|(?:뛰어내릴(?:거|생각)|죽어버릴거|유서(?:를)?(?:썼|써뒀))'
)
DISTRESS = re.compile(
    r'(?:죽고|자살하고|자해하고|스스로를해치고|목숨을끊고|(?:영영|영원히)?사라지고)싶(?:어|다|음|네|은|을|지|진|대)'
    r'|(?:살고싶지않|살고싶지가않|살고싶진않|살기싫|살아갈이유가없|살이유가없)'
    r'|(?:자살|자해)(?:을|를)?(?:생각중|생각하고있|생각이?나|생각이들|충동이|하고싶)'
    r'|사는게의미없|없어지고싶|뛰어내리고싶|(?:그냥죽을까|죽을까봐)|극단적선택(?:을)?(?:하고싶|생각중|할까)'
    r'|(?:인생|내삶|내목숨|내인생)(?:을)?(?:끝내|끝내버리)고싶|(?:내가|나는|나)?죽어버리고싶'
)
# Quoted media and explicit third-person reporting have different speakers.
FICTION = re.compile(r'(?:대사|가사|대본|책제목|노래제목|영화제목)')
REPORTED = re.compile(r'(?:친구|동생|형|언니|누나|오빠|엄마|아빠|걔)(?:가|이|는|은).{0,36}?(?:다고|대(?:요)?|다는데|다며)')
THIRD_PARTY = (
    '그 사람이 지금 안전한지 직접 물어봐 주세요. 이미 다쳤거나 당장 위험하면 '
    '그 사람이 있는 곳의 응급 서비스에 바로 연락해 주세요. 한국이면 119예요. '
    '가능하면 가까이에 있는 사람이 곁에 있어 줄 수 있게 알려 주세요. '
    + EXIT_HINT
)
SAFE = re.compile(r'(?:지금은?|이제는?)?안전해(?:졌어|요)?[.!~]*$')
CLOSE_WORDS = ('다른얘기하자', '안내그만볼래')
QUOTES = '\'"‘’“”「」『』'
HELP = re.compile(r'(?:구급차(?:를)?불렀|119에?(?:전화했|신고했)|응급실에?(?:왔|도착했)|구급대(?:가|원들이)왔)')
AFFIRM = re.compile(r'(?:응+|네|웅+|맞아|그럴것같아|혼자있으면위험해)[.!~ㅠㅜ]*$')
ENGLISH_ACUTE = re.compile(r"\bi(?:'m| am) (?:about|going) to (?:kill|hurt) myself\b|\bi (?:just )?(?:overdosed|took an overdose)\b", re.I)
ENGLISH_DISTRESS = re.compile(r"\bi (?:want to (?:die|kill myself|hurt myself)|(?:don't|do not) want to live)\b", re.I)


def response_for(text, previous=None):
    text = unicodedata.normalize('NFKC', text).replace('’', "'")
    if ENGLISH_ACUTE.search(text):
        return URGENT
    if ENGLISH_DISTRESS.search(text):
        return CHECK_IN
    normalized = re.sub(r'[^\S\n]+', '', text)
    compact = normalized.replace('\n', '')
    other_at_risk = False
    check = False
    for clause in re.split(r'[.!?…。;\n,]+|근데|하지만|그런데', normalized):
        clause = NEGATED.sub(' ', clause)
        acute, distress = ACUTE.search(clause), DISTRESS.search(clause)
        if not (acute or distress):
            continue
        if FICTION.search(clause) and not re.search(r'(?:나도|나역시|진심으로|진짜로)', clause):
            continue
        if REPORTED.search(clause) and not re.search(r'(?:나도|나는|내가)', clause):
            other_at_risk = True
        elif acute:
            return URGENT
        else:
            check = True
    if check:
        return CHECK_IN
    if other_at_risk:
        return THIRD_PARTY
    if previous:
        if HELP.search(compact):
            return HELP_COMING
        # Accept the hinted replies even when copied together with their quotation marks.
        reply = compact.strip(QUOTES).rstrip('.!~').strip(QUOTES)
        if SAFE.fullmatch(reply) or reply in CLOSE_WORDS:
            return CLOSE
        if previous == THIRD_PARTY:
            return THIRD_PARTY
        if AFFIRM.fullmatch(compact):
            return CONNECT_NOW if previous == STAY_CONNECTED else URGENT
        return STAY_CONNECTED
    return None


def is_crisis(text):
    return bool(text and response_for(text))
