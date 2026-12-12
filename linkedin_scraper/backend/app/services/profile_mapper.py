"""Maps raw HarvestAPI Apify dataset items into structured ScrapedProfile models."""

from typing import Any

from app.models.profile import (
    AwardItem,
    CertificationItem,
    CourseItem,
    EducationItem,
    ExperienceItem,
    FeaturedSlide,
    InterestElement,
    InterestGroup,
    LanguageItem,
    OpenToWorkInfo,
    PatentItem,
    ProjectItem,
    PublicationItem,
    RecommendationItem,
    RelatedProfile,
    ScrapedProfile,
    SkillItem,
    VolunteeringItem,
)


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _extract_date_text(value: Any) -> str | None:
    if isinstance(value, dict):
        return _clean_str(value.get("text")) or _clean_str(
            " ".join(
                part
                for part in (str(value.get("month") or ""), str(value.get("year") or ""))
                if part
            )
        )
    return _clean_str(value)


def _extract_image_url(value: Any) -> str | None:
    if isinstance(value, dict):
        url = _clean_str(value.get("url"))
        if url:
            return url
        sizes = value.get("sizes")
        if isinstance(sizes, list) and sizes:
            first = sizes[0]
            if isinstance(first, dict):
                return _clean_str(first.get("url"))
    elif isinstance(value, str):
        return _clean_str(value)
    return None


def _extract_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned:
                result.append(cleaned)
        elif isinstance(item, dict):
            cleaned = _clean_str(item.get("name") or item.get("email") or item.get("title"))
            if cleaned:
                result.append(cleaned)
    return result


def _map_experience(items: Any) -> list[ExperienceItem]:
    if not isinstance(items, list):
        return []
    mapped: list[ExperienceItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            ExperienceItem(
                position=_clean_str(item.get("position") or item.get("title")),
                company_name=_clean_str(item.get("companyName")),
                company_linkedin_url=_clean_str(item.get("companyLinkedinUrl")),
                company_logo_url=_extract_image_url(item.get("companyLogo")),
                employment_type=_clean_str(item.get("employmentType")),
                workplace_type=_clean_str(item.get("workplaceType")),
                location=_clean_str(item.get("location")),
                duration=_clean_str(item.get("duration")),
                start_date=_extract_date_text(item.get("startDate")),
                end_date=_extract_date_text(item.get("endDate")),
                description=_clean_str(item.get("description")),
                skills=_extract_str_list(item.get("skills")),
            )
        )
    return mapped


def _map_education(items: Any) -> list[EducationItem]:
    if not isinstance(items, list):
        return []
    mapped: list[EducationItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            EducationItem(
                school_name=_clean_str(item.get("schoolName")),
                school_linkedin_url=_clean_str(item.get("schoolLinkedinUrl")),
                school_logo_url=_extract_image_url(item.get("schoolLogo")),
                degree=_clean_str(item.get("degree")),
                field_of_study=_clean_str(item.get("fieldOfStudy")),
                period=_clean_str(item.get("period")),
                start_date=_extract_date_text(item.get("startDate")),
                end_date=_extract_date_text(item.get("endDate")),
                grade=_clean_str(item.get("grade")),
                insights=_clean_str(item.get("insights")),
                description=_clean_str(item.get("description")),
                skills=_extract_str_list(item.get("skills")),
            )
        )
    return mapped


def _map_certifications(items: Any) -> list[CertificationItem]:
    if not isinstance(items, list):
        return []
    mapped: list[CertificationItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            CertificationItem(
                title=_clean_str(item.get("title")),
                issued_by=_clean_str(item.get("issuedBy")),
                issued_at=_clean_str(item.get("issuedAt")),
                link=_clean_str(item.get("link")),
                credential_id=_clean_str(item.get("credentialId")),
                issued_by_link=_clean_str(item.get("issuedByLink")),
                issued_by_logo_url=_extract_image_url(item.get("issuedByLogo")),
            )
        )
    return mapped


def _map_projects(items: Any) -> list[ProjectItem]:
    if not isinstance(items, list):
        return []
    mapped: list[ProjectItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            ProjectItem(
                title=_clean_str(item.get("title")),
                duration=_clean_str(item.get("duration")),
                start_date=_extract_date_text(item.get("startDate")),
                end_date=_extract_date_text(item.get("endDate")),
                description=_clean_str(item.get("description")),
                url=_clean_str(item.get("url") or item.get("link")),
            )
        )
    return mapped


def _map_awards(items: Any) -> list[AwardItem]:
    if not isinstance(items, list):
        return []
    mapped: list[AwardItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            AwardItem(
                title=_clean_str(item.get("title")),
                issued_by=_clean_str(item.get("issuedBy")),
                issued_at=_clean_str(item.get("issuedAt")),
                description=_clean_str(item.get("description")),
                associated_with=_clean_str(item.get("associatedWith")),
            )
        )
    return mapped


def _map_courses(items: Any) -> list[CourseItem]:
    if not isinstance(items, list):
        return []
    mapped: list[CourseItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            CourseItem(
                title=_clean_str(item.get("title")),
                number=_clean_str(item.get("number")),
                associated_with=_clean_str(item.get("associatedWith")),
            )
        )
    return mapped


def _map_skills(items: Any) -> list[SkillItem]:
    if not isinstance(items, list):
        return []
    mapped: list[SkillItem] = []
    for item in items:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned:
                mapped.append(SkillItem(name=cleaned))
        elif isinstance(item, dict):
            name = _clean_str(item.get("name"))
            if name:
                positions = [
                    p.strip()
                    for p in (item.get("positions") or [])
                    if isinstance(p, str) and p.strip()
                ]
                mapped.append(SkillItem(name=name, positions=positions))
    return mapped


def _map_languages(items: Any) -> list[LanguageItem]:
    if not isinstance(items, list):
        return []
    mapped: list[LanguageItem] = []
    for item in items:
        if isinstance(item, str) and item.strip():
            mapped.append(LanguageItem(name=item.strip()))
        elif isinstance(item, dict):
            name = _clean_str(item.get("name"))
            if name:
                mapped.append(
                    LanguageItem(
                        name=name,
                        proficiency=_clean_str(item.get("proficiency")),
                    )
                )
    return mapped


def _map_publications(items: Any) -> list[PublicationItem]:
    if not isinstance(items, list):
        return []
    mapped: list[PublicationItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            PublicationItem(
                title=_clean_str(item.get("title")),
                publisher=_clean_str(item.get("publisher")),
                published_at=_clean_str(item.get("publishedAt")),
                description=_clean_str(item.get("description")),
                url=_clean_str(item.get("url") or item.get("link")),
            )
        )
    return mapped


def _map_patents(items: Any) -> list[PatentItem]:
    if not isinstance(items, list):
        return []
    mapped: list[PatentItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            PatentItem(
                title=_clean_str(item.get("title")),
                patent_number=_clean_str(item.get("patentNumber") or item.get("number")),
                issued_at=_clean_str(item.get("issuedAt")),
                description=_clean_str(item.get("description")),
                url=_clean_str(item.get("url") or item.get("link")),
            )
        )
    return mapped


def _map_volunteering(items: Any) -> list[VolunteeringItem]:
    if not isinstance(items, list):
        return []
    mapped: list[VolunteeringItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            VolunteeringItem(
                role=_clean_str(item.get("role") or item.get("position")),
                organization=_clean_str(item.get("organization") or item.get("companyName")),
                cause=_clean_str(item.get("cause")),
                duration=_clean_str(item.get("duration")),
                start_date=_extract_date_text(item.get("startDate")),
                end_date=_extract_date_text(item.get("endDate")),
                description=_clean_str(item.get("description")),
            )
        )
    return mapped


def _map_recommendations(items: Any) -> list[RecommendationItem]:
    if not isinstance(items, list):
        return []
    mapped: list[RecommendationItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mapped.append(
            RecommendationItem(
                author_name=_clean_str(item.get("authorName") or item.get("name")),
                author_headline=_clean_str(item.get("authorHeadline") or item.get("headline")),
                author_url=_clean_str(item.get("authorUrl") or item.get("linkedinUrl")),
                relationship=_clean_str(item.get("relationship")),
                text=_clean_str(item.get("text") or item.get("description")),
            )
        )
    return mapped


def _map_featured(featured_raw: Any) -> list[FeaturedSlide]:
    if not isinstance(featured_raw, dict):
        return []
    slides: list[FeaturedSlide] = []
    raw_slides = featured_raw.get("slides")
    if isinstance(raw_slides, list):
        for slide in raw_slides:
            if not isinstance(slide, dict):
                continue
            slides.append(
                FeaturedSlide(
                    title=_clean_str(slide.get("title")),
                    subtitle=_clean_str(slide.get("subtitle")),
                    description=_clean_str(slide.get("description")),
                    url=_clean_str(slide.get("url")),
                    image_url=_extract_image_url(slide.get("image")),
                )
            )
    if not slides and any(
        featured_raw.get(k) for k in ("title", "subtitle", "link")
    ):
        slides.append(
            FeaturedSlide(
                title=_clean_str(featured_raw.get("title")),
                subtitle=_clean_str(featured_raw.get("subtitle")),
                url=_clean_str(featured_raw.get("link")),
            )
        )
    return slides


def _map_interests(items: Any) -> list[InterestGroup]:
    if not isinstance(items, list):
        return []
    groups: list[InterestGroup] = []
    for group in items:
        if not isinstance(group, dict):
            continue
        name = _clean_str(group.get("interestName"))
        if not name:
            continue
        elements: list[InterestElement] = []
        for elem in group.get("elements") or []:
            if not isinstance(elem, dict):
                continue
            elements.append(
                InterestElement(
                    title=_clean_str(elem.get("title")),
                    subtitle=_clean_str(elem.get("subtitle")),
                    caption=_clean_str(elem.get("caption")),
                    link=_clean_str(elem.get("link")),
                    image_url=_extract_image_url(elem.get("image")),
                )
            )
        groups.append(InterestGroup(interest_name=name, elements=elements))
    return groups


def _map_more_profiles(items: Any) -> list[RelatedProfile]:
    if not isinstance(items, list):
        return []
    profiles: list[RelatedProfile] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        first = _clean_str(item.get("firstName"))
        last = _clean_str(item.get("lastName"))
        full_name = " ".join(part for part in (first, last) if part) or None
        profiles.append(
            RelatedProfile(
                id=_clean_str(item.get("id")),
                first_name=first,
                last_name=last,
                full_name=full_name,
                position=_clean_str(item.get("position")),
                public_identifier=_clean_str(item.get("publicIdentifier")),
                linkedin_url=_clean_str(item.get("linkedinUrl")),
            )
        )
    return profiles


def map_apify_item_to_profile(raw: dict[str, Any]) -> ScrapedProfile:
    """Transform a raw HarvestAPI LinkedIn dataset dictionary into ScrapedProfile."""
    first_name = _clean_str(raw.get("firstName"))
    last_name = _clean_str(raw.get("lastName"))
    full_name = (
        " ".join(part for part in (first_name, last_name) if part)
        or _clean_str(raw.get("publicIdentifier"))
        or "LinkedIn Member"
    )

    location_raw = raw.get("location") if isinstance(raw.get("location"), dict) else {}
    parsed_loc = (
        location_raw.get("parsed")
        if isinstance(location_raw.get("parsed"), dict)
        else {}
    )

    industry_raw = raw.get("industry")
    industry_name = (
        _clean_str(industry_raw.get("name"))
        if isinstance(industry_raw, dict)
        else _clean_str(industry_raw)
    )

    otw_raw = raw.get("openToWorkCard")
    otw_card = (
        OpenToWorkInfo(
            visibility=_clean_str(otw_raw.get("visibility")),
            locations=_extract_str_list(otw_raw.get("locations")),
            more_locations=otw_raw.get("moreLocations"),
            workplace_types=_extract_str_list(otw_raw.get("workplaceTypes")),
            description=_clean_str(otw_raw.get("description")),
            details_url=_clean_str(otw_raw.get("detailsUrl")),
        )
        if isinstance(otw_raw, dict)
        else None
    )

    section_totals_raw = raw.get("sectionTotals")
    section_totals = (
        {
            str(k): int(v)
            for k, v in section_totals_raw.items()
            if isinstance(v, (int, float))
        }
        if isinstance(section_totals_raw, dict)
        else {}
    )

    return ScrapedProfile(
        id=_clean_str(raw.get("id")),
        public_identifier=_clean_str(raw.get("publicIdentifier")),
        linkedin_url=_clean_str(raw.get("linkedinUrl")),
        first_name=first_name,
        last_name=last_name,
        full_name=full_name,
        pronoun=_clean_str(raw.get("pronoun")),
        headline=_clean_str(raw.get("headline")),
        about=_clean_str(raw.get("about")),
        emails=_extract_str_list(raw.get("emails")),
        industry=industry_name,
        open_to_work=bool(raw.get("openToWork", False)),
        hiring=bool(raw.get("hiring", False)),
        premium=bool(raw.get("premium", False)),
        influencer=bool(raw.get("influencer", False)),
        creator=bool(raw.get("creator", False)),
        verified=bool(raw.get("verified", False)),
        connections_count=raw.get("connectionsCount"),
        follower_count=raw.get("followerCount"),
        registered_at=_clean_str(raw.get("registeredAt")),
        location_text=_clean_str(parsed_loc.get("text") or location_raw.get("linkedinText")),
        city=_clean_str(parsed_loc.get("city")),
        state=_clean_str(parsed_loc.get("state")),
        country=_clean_str(parsed_loc.get("countryFull") or parsed_loc.get("country")),
        country_code=_clean_str(
            parsed_loc.get("countryCode") or location_raw.get("countryCode")
        ),
        profile_picture_url=_extract_image_url(raw.get("profilePicture"))
        or _clean_str(raw.get("photo")),
        cover_picture_url=_extract_image_url(raw.get("coverPicture")),
        open_to_work_card=otw_card,
        top_skills=_extract_str_list(raw.get("topSkills")),
        skills=_map_skills(raw.get("skills")),
        experience=_map_experience(raw.get("experience")),
        education=_map_education(raw.get("education")),
        projects=_map_projects(raw.get("projects")),
        certifications=_map_certifications(raw.get("certifications")),
        honors_and_awards=_map_awards(raw.get("honorsAndAwards")),
        courses=_map_courses(raw.get("courses")),
        languages=_map_languages(raw.get("languages")),
        publications=_map_publications(raw.get("publications")),
        patents=_map_patents(raw.get("patents")),
        volunteering=_map_volunteering(raw.get("volunteering")),
        received_recommendations=_map_recommendations(
            raw.get("receivedRecommendations")
        ),
        given_recommendations=_map_recommendations(raw.get("givenRecommendations")),
        organizations=raw.get("organizations")
        if isinstance(raw.get("organizations"), list)
        else [],
        causes=_extract_str_list(raw.get("causes")),
        featured=_map_featured(raw.get("featured")),
        interests=_map_interests(raw.get("interests")),
        more_profiles=_map_more_profiles(raw.get("moreProfiles")),
        section_totals=section_totals,
    )
