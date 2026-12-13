# Cloud Video Converter

A cloud-based video conversion service built on AWS for the *Bulut Bilişim*
(Cloud Computing) course at Samsun Üniversitesi. A user uploads a video, which
is stored in Amazon S3. A conversion job is placed on an Amazon SQS queue, and
container-based workers running FFmpeg pick up jobs from the queue, convert the
video to several resolutions (e.g. 480p and 720p), and save the results back to
S3. The main experiment measures how the total processing time changes as the
number of workers increases.

## Amaç / Goal

## Architecture

## Cloud services

## Setup

## Results

## Cost

## AI usage statement
