"""DRF serializers — signup, signin (custom JWT payload), user CRUD."""
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import User, UserRole


# ─── User shape used in API responses ───────────────────────────────────────

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ('id', 'user_id', 'full_name', 'email', 'phone_number', 'role',
                  'is_active', 'is_staff', 'created_at', 'updated_at')
        read_only_fields = ('id', 'user_id', 'is_staff', 'created_at', 'updated_at')


# ─── Signup (public) ────────────────────────────────────────────────────────

class SignupSerializer(serializers.Serializer):
    full_name        = serializers.CharField(max_length=150)
    email            = serializers.EmailField()
    phone_number     = serializers.CharField(max_length=20)
    password         = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(write_only=True, min_length=8)

    def validate_email(self, value):
        v = value.strip().lower()
        if User.objects.filter(email__iexact=v).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return v

    def validate_phone_number(self, value):
        v = str(value).strip()
        if User.objects.filter(phone_number=v).exists():
            raise serializers.ValidationError('A user with this phone number already exists.')
        return v

    def validate(self, attrs):
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        validate_password(attrs['password'])
        return attrs

    def create(self, validated_data):
        validated_data.pop('confirm_password')
        return User.objects.create_user(**validated_data)


# ─── Signin (JWT with extra claims + response body) ─────────────────────────

class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Adds role/full_name/email + user_uuid to JWT claims and returns user in body."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['user_uuid'] = str(user.user_id)
        token['email']     = user.email
        token['full_name'] = user.full_name
        token['role']      = user.role
        token['is_admin']  = user.is_admin
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        data['user'] = UserSerializer(self.user).data
        return data


# ─── Admin user-management serializers ──────────────────────────────────────

class AdminUserCreateSerializer(serializers.ModelSerializer):
    """Admin creates a user with password + role."""
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ('id', 'full_name', 'email', 'phone_number',
                  'password', 'role', 'is_active', 'is_staff')

    def validate_email(self, value):
        v = value.strip().lower()
        if User.objects.filter(email__iexact=v).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return v

    def validate_phone_number(self, value):
        v = str(value).strip()
        if User.objects.filter(phone_number=v).exists():
            raise serializers.ValidationError('A user with this phone number already exists.')
        return v

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        password = validated_data.pop('password')
        role = validated_data.pop('role', UserRole.USER)
        is_active = validated_data.pop('is_active', True)
        is_staff = validated_data.pop('is_staff', False)
        user = User.objects.create_user(password=password, role=role, **validated_data)
        user.is_active = is_active
        user.is_staff = is_staff
        user.save(update_fields=['is_active', 'is_staff'])
        return user


class AdminUserUpdateSerializer(serializers.ModelSerializer):
    """Admin partial-update: any field, including role + is_active."""
    password = serializers.CharField(write_only=True, required=False, min_length=8)

    class Meta:
        model = User
        fields = ('id', 'full_name', 'email', 'phone_number',
                  'password', 'role', 'is_active', 'is_staff')

    def validate_email(self, value):
        v = value.strip().lower()
        qs = User.objects.filter(email__iexact=v)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return v

    def validate_phone_number(self, value):
        v = str(value).strip()
        qs = User.objects.filter(phone_number=v)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('A user with this phone number already exists.')
        return v

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        for k, v in validated_data.items():
            setattr(instance, k, v)
        if password:
            instance.set_password(password)
        instance.save()
        return instance
