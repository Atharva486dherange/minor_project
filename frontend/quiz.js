// A practice session stays in the browser; all generated strings render as text.
let studyQuiz = null;
let quizGeneration = 0;

function resetStudyQuiz() {
    ++quizGeneration;
    studyQuiz = null;
    document.getElementById('quiz-stage').replaceChildren();
    document.getElementById('quiz-status').textContent = '';
    document.getElementById('quiz-generate-btn').disabled = false;
}

function quizElement(tag, text, classes = '') {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = classes;
    return element;
}

async function generateDocumentQuiz() {
    if (typeof openStudyTab === 'function') openStudyTab('quiz');
    const topic = document.getElementById('quiz-topic').value.trim();
    const source = currentLoadedDocText || document.getElementById('doc-text-input').value.trim();
    const status = document.getElementById('quiz-status');
    const button = document.getElementById('quiz-generate-btn');
    if (!source && !topic) {
        status.textContent = 'Enter an exam topic, paste notes, or summarize a document first.';
        return;
    }
    const generation = ++quizGeneration;
    button.disabled = true;
    studyQuiz = null;
    document.getElementById('quiz-stage').replaceChildren();
    status.textContent = 'Creating your practice questions…';
    try {
        const response = await fetch(`${API_URL}/docs/quiz`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                document_text: source,
                topic,
                count: Number(document.getElementById('quiz-count').value),
                difficulty: document.getElementById('quiz-difficulty').value
            })
        });
        const quiz = await response.json();
        if (!response.ok) throw new Error(quiz.error || 'Could not create a quiz.');
        if (generation !== quizGeneration) return;
        studyQuiz = { ...quiz, index: 0, answers: [] };
        status.textContent = quiz.context_truncated
            ? 'This quiz uses the first part of your document. AI practice questions may contain mistakes; check your course materials.'
            : `Based on your ${quiz.source === 'document' ? 'document' : 'topic'}. AI practice questions may contain mistakes; check your course materials.`;
        renderQuizQuestion();
        document.getElementById('study-quiz').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
        if (generation === quizGeneration) status.textContent = error.message;
    } finally {
        if (generation === quizGeneration) button.disabled = false;
    }
}

function renderQuizQuestion() {
    const stage = document.getElementById('quiz-stage');
    stage.replaceChildren();
    if (!studyQuiz) return;
    const { questions, index } = studyQuiz;
    if (index >= questions.length) {
        renderQuizScore();
        return;
    }
    const item = questions[index];
    stage.append(quizElement('p', `Question ${index + 1} of ${questions.length}`, 'text-xs text-ink-muted'));
    const heading = quizElement('h3', item.question, 'text-sm font-semibold text-ink');
    heading.tabIndex = -1;
    stage.append(heading);
    const choices = quizElement('div', '', 'grid gap-2');
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-label', 'Answer options');
    item.options.forEach((option, optionIndex) => {
        const button = quizElement('button', `${String.fromCharCode(65 + optionIndex)}. ${option}`,
            'w-full text-left border border-line rounded-tight px-3 py-3 text-xs bg-surface text-ink');
        button.type = 'button';
        button.addEventListener('click', () => answerQuizQuestion(optionIndex));
        choices.append(button);
    });
    stage.append(choices);
    heading.focus();
}

function answerQuizQuestion(optionIndex) {
    if (!studyQuiz || studyQuiz.index >= studyQuiz.questions.length ||
        studyQuiz.answers[studyQuiz.index] !== undefined) return;
    const { index, questions } = studyQuiz;
    const item = questions[index];
    studyQuiz.answers[index] = optionIndex;
    const stage = document.getElementById('quiz-stage');
    const buttons = stage.querySelectorAll('button');
    buttons.forEach((button, position) => {
        button.disabled = true;
        if (position === item.correct_index) {
            button.textContent += ' — Correct answer';
            button.style.borderColor = '#059669';
        } else if (position === optionIndex) {
            button.textContent += ' — Your answer';
            button.style.borderColor = '#e11d48';
        }
    });
    const correct = optionIndex === item.correct_index;
    const feedback = quizElement('p', `${correct ? 'Correct!' : 'Not quite.'} ${item.explanation}`,
        'text-xs text-ink leading-relaxed border border-line rounded-tight p-3');
    feedback.setAttribute('role', 'status');
    stage.append(feedback);
    const next = quizElement('button', index === questions.length - 1 ? 'See my score' : 'Next question',
        'bg-accent text-white rounded-tight px-4 py-2 text-xs');
    next.type = 'button';
    next.addEventListener('click', () => {
        studyQuiz.index += 1;
        renderQuizQuestion();
    });
    stage.append(next);
    next.focus();
}

function renderQuizScore() {
    const stage = document.getElementById('quiz-stage');
    const { questions, answers } = studyQuiz;
    const score = questions.filter((question, index) => question.correct_index === answers[index]).length;
    stage.append(quizElement('h3', `You scored ${score} out of ${questions.length} (${Math.round(score / questions.length * 100)}%)`,
        'text-sm font-semibold text-ink'));
    stage.append(quizElement('p', score === questions.length
        ? 'Great work. Try a harder quiz to keep practicing.'
        : 'Review these questions, then try again.', 'text-xs text-ink-muted'));
    questions.forEach((question, index) => {
        const review = quizElement('details', '', 'border border-line rounded-tight p-3 text-xs text-ink');
        const correct = question.correct_index === answers[index];
        review.append(quizElement('summary', `${index + 1}. ${correct ? 'Correct' : 'Review'} — ${question.question}`));
        review.append(quizElement('p', `Your answer: ${question.options[answers[index]]}`, 'mt-2'));
        review.append(quizElement('p', `Correct answer: ${question.options[question.correct_index]}`, 'mt-2'));
        review.append(quizElement('p', question.explanation, 'mt-2'));
        stage.append(review);
    });
    const retry = quizElement('button', 'Retry these questions', 'border border-line rounded-tight px-4 py-2 text-xs text-ink');
    retry.type = 'button';
    retry.addEventListener('click', () => {
        studyQuiz.index = 0;
        studyQuiz.answers = [];
        renderQuizQuestion();
    });
    stage.append(retry);
}
