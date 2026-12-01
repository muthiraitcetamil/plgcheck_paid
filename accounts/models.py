from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    AFFILIATIONS = [("student", "Student"), ("professor", "Professor"), ("marketer", "Marketer"),
                    ("writer", "Writer"), ("other", "Other")]
    full_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField("email address", unique=True)
    phone = models.CharField(max_length=20, blank=True)
    affiliation = models.CharField(max_length=20, choices=AFFILIATIONS, default="student")

    def display_name(self):
        return self.full_name or self.username
