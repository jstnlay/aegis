"""
Assessments serializers.

Role-based field access:
- Only the assessment's author, and admins, receive correct_answer
- Students and parents never receive the answer key
"""

from rest_framework import serializers

from apps.accounts.models import StudentProfile
from apps.academics.models import Section
from apps.chatbot.question_generator import MAX_DRAFTS

from .models import Assessment, AssessmentQuestion, AssessmentResult


class QuestionDraftSerializer(serializers.Serializer):
    """
    `POST /assessments/question-drafts/` body (FR-027).

    `true_false` is accepted by `ChoiceField` and then refused by the generator
    with a named error code, because "unsupported type" and "invalid type" are
    different answers to give a counselor and only one of them explains itself.
    """

    topic = serializers.CharField(max_length=200, min_length=3)
    question_type = serializers.ChoiceField(
        choices=AssessmentQuestion.QuestionType.choices
    )
    count = serializers.IntegerField(min_value=1, max_value=MAX_DRAFTS, default=1)
    # Optional: the kind of assessment being authored. It selects the item
    # bank, so a teacher authoring an academic assessment gets academic
    # stems instead of whatever a chat-trained classifier guesses.
    assessment_type = serializers.ChoiceField(
        choices=Assessment.AssessmentType.choices, required=False
    )


class AssessmentQuestionSerializer(serializers.ModelSerializer):
    """
    Serializer for assessment questions.

    Excludes correct_answer unless the caller is the assessment's author or an
    admin. See ``to_representation`` for the measured reason.
    """
    
    class Meta:
        model = AssessmentQuestion
        fields = (
            "id",
            "assessment",
            "question_text",
            "question_type",
            "order",
            "options",
            "correct_answer",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")
        # AssessmentQuestion.Meta.unique_together. Stated here as well so a
        # collision is a serializer 400 rather than a Django ValidationError
        # raised from full_clean() inside Model.save().
        validators = [
            serializers.UniqueTogetherValidator(
                queryset=AssessmentQuestion.objects.all(),
                fields=("assessment", "order"),
            ),
        ]

    def _field_under_validation(self, attrs, field):
        """Submitted value for `field`, falling back to the stored value.

        Required for PATCH, where only the submitted keys are present but the
        rules below still reason over the whole question.
        """
        if field in attrs:
            return attrs[field]
        if self.instance is not None:
            return getattr(self.instance, field, None)
        return None

    def validate(self, attrs):
        """Mirror ``AssessmentQuestion.clean()``.

        Every rule below already exists on the model and is reproduced verbatim
        - no rule is added, relaxed or reordered. The duplication is necessary
        because the model cannot report them as client errors: ``save()`` calls
        ``full_clean()``, whose ``django.core.exceptions.ValidationError`` DRF
        does not handle, so every one of these payloads returned HTTP 500.
        """
        question_type = self._field_under_validation(attrs, "question_type")
        options = self._field_under_validation(attrs, "options")
        correct_answer = self._field_under_validation(attrs, "correct_answer")

        if question_type == AssessmentQuestion.QuestionType.MULTIPLE_CHOICE:
            if not options or not isinstance(options, list) or len(options) < 2:
                raise serializers.ValidationError(
                    {
                        "options": (
                            "Multiple choice questions must have at least 2 "
                            "options as a JSON array."
                        )
                    }
                )
            if correct_answer and options and correct_answer not in options:
                raise serializers.ValidationError(
                    {"correct_answer": "Correct answer must be one of the provided options."}
                )

        if question_type == AssessmentQuestion.QuestionType.LIKERT:
            if not options or not isinstance(options, list) or len(options) < 2:
                raise serializers.ValidationError(
                    {
                        "options": (
                            "Likert questions must have at least 2 scale "
                            "options as a JSON array."
                        )
                    }
                )

        if question_type == AssessmentQuestion.QuestionType.TRUE_FALSE:
            if correct_answer and correct_answer not in ["True", "False"]:
                raise serializers.ValidationError(
                    {
                        "correct_answer": (
                            "True/False correct answer must be 'True' or 'False'."
                        )
                    }
                )

        return attrs
    
    def to_representation(self, instance):
        """Remove correct_answer from anyone who is not the assessment's author.

        The answer key is author material. It is needed to write and to review
        questions (``assessment__created_by``) and is available to admins, who
        already hold full object-level authority over every assessment via
        ``IsAssessmentCreator``.

        Everyone else must not receive it. The previous rule removed it only
        for ``role == 'student'`` on a published assessment, which left a
        parent - who is served a published assessment through the same nested
        ``questions`` field - reading back every answer key. Measured before
        this change on one published assessment targeted at a linked child:

            guidance   correct_answer=['A']
            student    correct_answer=[<absent>]
            parent     correct_answer=['A']
            admin      correct_answer=['A']
        """
        data = super().to_representation(instance)
        request = self.context.get('request')

        if request and hasattr(request, 'user'):
            user = request.user
            if user.role != 'admin' and instance.assessment.created_by_id != user.id:
                data.pop('correct_answer', None)

        return data


class AssessmentSerializer(serializers.ModelSerializer):
    """
    Serializer for assessments.
    
    Includes nested questions on detail views.
    """
    
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True)
    questions = AssessmentQuestionSerializer(many=True, read_only=True)
    target_sections_details = serializers.SerializerMethodField()
    target_students_details = serializers.SerializerMethodField()
    quarter_name = serializers.CharField(source="quarter.name", read_only=True, default=None)
    # Optional on input: inferred from assessment_type when omitted (§D.3)
    creator_role = serializers.ChoiceField(
        choices=Assessment.CreatorRole.choices,
        required=False,
    )
    
    class Meta:
        model = Assessment
        fields = (
            "id",
            "title",
            "description",
            "assessment_type",
            "creator_role",
            "created_by",
            "created_by_name",
            "target_sections",
            "target_sections_details",
            "target_students",
            "target_students_details",
            "quarter",
            "quarter_name",
            "time_limit_minutes",
            "is_published",
            "published_at",
            "deadline",
            "ai_generated",
            "review_status",
            "reviewed_by",
            "reviewed_at",
            "review_note",
            "questions",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id", "created_by", "published_at", "ai_generated",
            "review_status", "reviewed_by", "reviewed_at", "review_note",
            "created_at", "updated_at",
        )
    
    def get_target_sections_details(self, obj):
        """Return basic info about target sections."""
        return [
            {
                "id": str(section.id),
                "name": section.name,
                "grade_level": section.grade_level.name,
            }
            for section in obj.target_sections.all()
        ]
    
    def get_target_students_details(self, obj):
        """Return basic info about target students."""
        return [
            {
                "id": str(student.id),
                "student_id": student.student_id,
                "name": student.user.full_name,
            }
            for student in obj.target_students.all()
        ]
    
    def validate(self, data):
        """Validate creator_role and assessment_type consistency.

        creator_role may be omitted on create; it is then inferred from the
        assessment_type (academic -> faculty, wellness/behavioral -> guidance)
        and still validated against the requesting user's role.
        """
        request = self.context.get('request')
        assessment_type = data.get('assessment_type') or (self.instance.assessment_type if self.instance else None)

        # Bounded authoring input (TC-GUI-10 / FR-027). The model caps the
        # title at 255; description and time limit had no upper bound, so an
        # accidental paste could store an essay-length brief or a 100-hour
        # timer. The form mirrors these numbers.
        description = data.get('description')
        if description is not None and len(description) > 2000:
            raise serializers.ValidationError({
                "description": "Description must be 2000 characters or fewer."
            })
        time_limit = data.get('time_limit_minutes')
        if time_limit is not None and not 1 <= time_limit <= 600:
            raise serializers.ValidationError({
                "time_limit_minutes": "Time limit must be between 1 and 600 minutes."
            })

        creator_role = data.get('creator_role')
        if not creator_role and self.instance:
            creator_role = self.instance.creator_role
        if not creator_role:
            # Infer from assessment type per approved ownership rules (§D.3)
            if assessment_type == 'academic':
                creator_role = 'faculty'
            elif assessment_type in ('wellness', 'behavioral'):
                creator_role = 'guidance'
            data['creator_role'] = creator_role
        
        if request and hasattr(request, 'user'):
            user = request.user
            
            # Validate user role matches creator_role
            if creator_role == 'faculty' and user.role != 'faculty':
                raise serializers.ValidationError({
                    "creator_role": "Only faculty users can create assessments with creator_role='faculty'."
                })
            
            if creator_role == 'guidance' and user.role != 'guidance':
                raise serializers.ValidationError({
                    "creator_role": "Only guidance users can create assessments with creator_role='guidance'."
                })
            
            # Validate assessment_type matches creator_role
            if assessment_type == 'academic' and creator_role != 'faculty':
                raise serializers.ValidationError({
                    "creator_role": "Academic assessments must have creator_role='faculty'."
                })
            
            if assessment_type in ['wellness', 'behavioral'] and creator_role != 'guidance':
                raise serializers.ValidationError({
                    "creator_role": "Wellness/behavioral assessments must have creator_role='guidance'."
                })
        
        return data
    
    def create(self, validated_data):
        """Set created_by to current user."""
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            validated_data['created_by'] = request.user
        return super().create(validated_data)


class AssessmentListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for assessment list views.
    
    Excludes nested questions to reduce payload size.
    """
    
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True)
    question_count = serializers.SerializerMethodField()
    target_count = serializers.SerializerMethodField()
    
    class Meta:
        model = Assessment
        fields = (
            "id",
            "title",
            "description",
            "assessment_type",
            "creator_role",
            "created_by",
            "created_by_name",
            "time_limit_minutes",
            "is_published",
            "published_at",
            "deadline",
            "ai_generated",
            "review_status",
            "question_count",
            "target_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id", "created_by", "published_at", "ai_generated",
            "review_status", "created_at", "updated_at",
        )
    
    def get_question_count(self, obj):
        """Return number of questions in the assessment."""
        return obj.questions.count()

    def get_target_count(self, obj):
        """
        How many students or sections will receive this assessment.

        `0` is the row the Cycle-5 log hit: a draft deployed to nobody appeared
        under "none" and reached no student (TC-GUI-10, TC-GUI-11). The deploy
        endpoint refuses that; this field lets the screen say so before the
        counselor tries, the way `question_count` already does.
        """
        return obj.target_students.count() + obj.target_sections.count()


class AssessmentResultSerializer(serializers.ModelSerializer):
    """
    Serializer for assessment results.
    """
    
    assessment_title = serializers.CharField(source="assessment.title", read_only=True)
    student_name = serializers.CharField(source="student.user.full_name", read_only=True)
    student_id = serializers.CharField(source="student.student_id", read_only=True)
    
    class Meta:
        model = AssessmentResult
        fields = (
            "id",
            "assessment",
            "assessment_title",
            "student",
            "student_name",
            "student_id",
            "answers",
            "score",
            "total_possible",
            "percentage",
            "status",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "student", "status", "score", "total_possible", "percentage", "started_at", "completed_at", "created_at", "updated_at")
    
    def validate(self, data):
        """Validate answers structure and completed immutability (SEC-008)."""
        # SEC-008: Completed results are immutable — block any mutation attempt
        # Admins are exempt (consistent with existing full-access permission model)
        if self.instance and self.instance.status == "completed":
            request = self.context.get('request')
            is_admin = request and hasattr(request, 'user') and request.user.role == "admin"
            if not is_admin:
                raise serializers.ValidationError({
                    "detail": "Completed assessment results cannot be modified."
                })

        answers = data.get('answers')
        
        if answers is not None:
            if not isinstance(answers, dict):
                raise serializers.ValidationError({
                    "answers": "Answers must be a JSON object."
                })
            
            # Validate that all answer keys are valid question IDs for this assessment
            assessment = data.get('assessment') or (self.instance.assessment if self.instance else None)
            if assessment:
                valid_question_ids = set(str(q.id) for q in assessment.questions.all())
                provided_question_ids = set(answers.keys())
                
                invalid_ids = provided_question_ids - valid_question_ids
                if invalid_ids:
                    raise serializers.ValidationError({
                        "answers": f"Invalid question IDs: {', '.join(invalid_ids)}"
                    })
        
        return data
    
    def create(self, validated_data):
        """Set student to current user's profile."""
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            user = request.user
            if user.role == 'student' and hasattr(user, 'student_profile'):
                validated_data['student'] = user.student_profile
        return super().create(validated_data)


class AssessmentResultListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for assessment result list views.
    """
    
    assessment_title = serializers.CharField(source="assessment.title", read_only=True)
    student_name = serializers.CharField(source="student.user.full_name", read_only=True)
    student_id = serializers.CharField(source="student.student_id", read_only=True)
    
    class Meta:
        model = AssessmentResult
        fields = (
            "id",
            "assessment",
            "assessment_title",
            "student",
            "student_name",
            "student_id",
            "score",
            "total_possible",
            "percentage",
            "status",
            "started_at",
            "completed_at",
        )
        read_only_fields = fields  # All fields read-only in list view


class AssessmentGenerationSerializer(serializers.Serializer):
    """`POST /assessments/assessments/generate-draft/` body."""

    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    topic = serializers.CharField(max_length=200, min_length=3)
    question_type = serializers.ChoiceField(
        choices=AssessmentQuestion.QuestionType.choices,
        default=AssessmentQuestion.QuestionType.MULTIPLE_CHOICE,
    )
    count = serializers.IntegerField(min_value=1, max_value=20, default=5)
    target_sections = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=Section.objects.all()
    )
    target_students = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=StudentProfile.objects.all()
    )


class AssessmentReviewSerializer(serializers.Serializer):
    """`POST /assessments/assessments/{id}/review/` body."""

    decision = serializers.ChoiceField(
        choices=(
            Assessment.ReviewStatus.APPROVED,
            Assessment.ReviewStatus.CHANGES_REQUESTED,
        )
    )
    note = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000
    )
