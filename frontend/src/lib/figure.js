// 큰 글자로 보여줄 값인지. 그 자리는 4.25%나 유지처럼 짧은 값에 맞춰져 있는데, 실제 분석은 대부분 20자 안팎의 문구를 준다.
export const isBig = (value) => value.length <= 3 || /^[\d.,%+~-]{1,6}$/.test(value)
